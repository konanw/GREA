"""Run proven landing pads in Unicorn, modeling only unwind and runtime helpers."""

import unicorn as uc
from unicorn import arm64_const as reg

X = [getattr(reg, f"UC_ARM64_REG_X{i}") for i in range(31)]


class NativeHandlers:
    def __init__(self, trace, handlers):
        self.trace = trace
        self.cpu = trace.cpu
        self.sites = {int(pc): handler for pc, handler in handlers.items()}
        self.frames = []
        self.caught = {}
        self.pending = None
        self.payloads = 0
        addresses = set(self.sites) | {pc + 4 for pc in self.sites}
        # The normal STRB may also be a target of a branch bypassing
        # the try. Only a returning protected BL owns that cleanup.
        self.cleanups = {handler["cleanups"][-1] for handler in self.sites.values() if handler.get("cleanups")}
        self.cleanups.update(handler["cleanups"][0] for handler in self.sites.values() if handler.get("stackFinally"))
        addresses.update(self.cleanups)
        for handler in self.sites.values():
            for layer in (handler, *handler.get("outerCleanups", ())):
                addresses.update(layer["helpers"].values())
        for pc in addresses:
            self.cpu.hook_add(uc.UC_HOOK_CODE, self.hook, begin=pc, end=pc)

    def hook(self, cpu, pc, size, context):
        if self.pending:
            # Both a landing trampoline and a shared rethrow block can
            # coincide with a different protected call's return address.
            # Only intercept helpers belonging to the active LSDA row.
            if pc in self.pending[0]["helpers"].values():
                self.helper(pc)
            return
        sp = cpu.reg_read(reg.UC_ARM64_REG_SP)
        returning = self.frames and self.frames[-1][:2] == (pc - 4, sp)
        if self.trace.boundary and (pc in self.cleanups or returning and pc in self.sites[pc-4].get("cleanups", ())):
            self.trace.boundary.events.append(dict(callee="Finally", args=[]))
        caught = self.caught.get(sp)
        if caught and pc == caught[0]:
            _, kind, payload = self.caught.pop(sp)
            if cpu.reg_read(X[0]) != payload:
                raise ValueError("Matched rethrow lost the original exception")
            if pc in self.sites:
                # The inner finally has completed. The proven rethrow
                # enters the outer handler in this same native frame.
                self.frames.append((pc, sp, [cpu.reg_read(r) for r in X[19:30]]))
            self.trace.raise_exception(kind)
            return
        if returning:
            self.frames.pop()
        if pc in self.sites:
            self.frames.append((pc, sp, [cpu.reg_read(r) for r in X[19:30]]))

    def land(self, kind):
        """Restore the protected caller and enter the wrapper's selector-1 branch."""
        if self.pending:
            raise ValueError("Unexpected exception inside a native landing pad")
        if not self.frames:
            self.caught.clear()
            return False
        pc, sp, saved = self.frames.pop()
        # Unwind past any earlier catch in this frame. An exception from
        # its body supersedes the pending managed exception.
        self.caught = {at: value for at, value in self.caught.items() if at > sp}
        handler = self.sites[pc]
        self.cpu.reg_write(reg.UC_ARM64_REG_SP, sp)
        for register, value in zip(X[19:30], saved, strict=True):
            self.cpu.reg_write(register, value)
        for layer in (handler, *handler.get("outerCleanups", ())):
            if "nullReceiver" in layer and self.cpu.reg_read(X[layer["nullReceiver"]]):
                raise ValueError("Native cleanup receiver was not null")
            context = layer.get("cleanupRegister")
            if context is not None and self.cpu.reg_read(X[context]) != layer["cleanupSlot"]:
                raise ValueError("Native cleanup context differs from the proven metadata slot")
        # Buffers 0..8 are reserved for the method's ABI inputs and result.
        if self.payloads >= 32:
            raise ValueError("Native exception fixture capacity exceeded")
        wrapper = self.trace.record_buffer(9 + self.payloads, bytes(4096 if handler.get("payloadRegister") else 24))
        if handler.get("payloadRegister") or handler.get("payloadCall") or "matchedRethrow" in handler["helpers"]:
            self.payloads += 1
        self.cpu.mem_write(wrapper, (wrapper + 8).to_bytes(8, "little") + (wrapper + 16).to_bytes(8, "little"))
        self.pending = handler, kind, wrapper
        self.cpu.reg_write(X[0], wrapper)
        self.cpu.reg_write(X[1], 1)
        self.cpu.reg_write(reg.UC_ARM64_REG_PC, handler["landingPad"])
        return True

    def helper(self, pc):
        handler, kind, wrapper = self.pending
        cpu = self.cpu
        helpers = handler["helpers"]
        check = next((c for c in handler.get("checks", ()) if pc in (c["resolve"], c["assign"])), None)
        if pc == helpers["begin"]:
            if cpu.reg_read(X[0]) != wrapper:
                raise ValueError("Native catch changed the wrapper")
        elif check and pc == check["resolve"]:
            if cpu.reg_read(X[0]) != check["slot"]:
                raise ValueError("Unexpected catch type metadata")
            cpu.reg_write(X[0], check["slot"])
        elif check and pc == check["assign"]:
            if cpu.reg_read(X[0]) != check["slot"] or cpu.reg_read(X[1]) != wrapper + 16:
                raise ValueError("Unexpected exception assignability operands")
            # These are script roles, never short names from source metadata.
            types = {"IOException": "System.IO.IOException", "ObjectDisposedException": "System.ObjectDisposedException",
                     "SocketException": "System.Net.Sockets.SocketException",
                     "SecurityException": "System.Security.SecurityException",
                     "CryptographicException": "System.Security.Cryptography.CryptographicException",
                     "UnauthorizedAccessException": "System.UnauthorizedAccessException"}
            for role in ("NullReferenceException", "IndexOutOfRangeException", "InvalidOperationException"):
                types[role] = "System." + role
            match = (check["catchType"] in ("System.Exception", types.get(kind))
                     or kind == "ObjectDisposedException" and check["catchType"] == "System.InvalidOperationException")
            cpu.reg_write(X[0], int(match))
        elif pc == helpers.get("filterEnd"):
            if cpu.reg_read(X[handler["filterSaved"]]) != wrapper + 8:
                raise ValueError("First filter lost the exception payload")
        elif pc == helpers["end"]:
            if "checks" in handler or "cleanups" in handler:
                if "matchedRethrow" in helpers or handler.get("payloadCall"):
                    if cpu.reg_read(X[handler["saved"]]) != wrapper + 8:
                        raise ValueError("Catch did not preserve its payload")
                register = handler.get("payloadRegister")
                if register and cpu.reg_read(X[register]) != wrapper + 8:
                    raise ValueError("Catch did not preserve its saved object")
                if (register or handler.get("payloadCall")) and self.trace.boundary:
                    boundary = self.trace.boundary
                    if register:
                        boundary.bind_exception(wrapper + 16, kind)
                    boundary.exceptions[wrapper + 8] = f"exception:{len(boundary.events)}:{kind}"
                if "matchedRethrow" in helpers:
                    self.caught[cpu.reg_read(reg.UC_ARM64_REG_SP)] = helpers["matchedRethrow"], kind, wrapper + 8
                self.pending = None
                if handler.get("tail"):
                    cpu.reg_write(reg.UC_ARM64_REG_PC, cpu.reg_read(X[30]))
                    return
        elif pc in (helpers.get("rethrow"), helpers.get("filterThrow"), helpers.get("mismatch")):
            # The verified mismatch suffix rewraps the object in the saved wrapper.
            mismatch = pc == helpers.get("mismatch")
            if (not mismatch and cpu.reg_read(X[0]) != wrapper + 8
                    or mismatch and cpu.reg_read(X[handler["saved"]]) != wrapper):
                raise ValueError("Native rethrow changed the exception object")
            if outer := handler.get("outerCleanups"):
                # Execute the next landing pad with the current callee-saved
                # registers and the same managed payload.
                self.pending = dict(outer[0], outerCleanups=outer[1:]), kind, wrapper
                cpu.reg_write(X[0], wrapper)
                cpu.reg_write(X[1], 1)
                cpu.reg_write(reg.UC_ARM64_REG_PC, outer[0]["landingPad"])
                return
            self.pending = None
            self.trace.raise_exception(kind)
            return
        else:
            raise ValueError("Unexpected exception helper")
        cpu.reg_write(X[30], pc + 4)
        cpu.reg_write(reg.UC_ARM64_REG_PC, pc + 4)

    def finish(self):
        self.payloads = 0
        self.caught.clear()
        if self.frames or self.pending:
            raise ValueError("Native exception region did not complete")
