"""Compile the union of verified boundary recorders once, then isolate each chunk."""

from pathlib import Path
from threading import Lock

from grea.recovery.io import new_output, safe, sha, write_json
from grea.recovery.output_limits import digest_file
from .address_fixtures import object_type
from .behavior import _execute, _load_inputs, _plan, _prepare_build, _process
from .behavior_boundary import BoundaryCases, instrument
from .closed_values import byref_like
from .layout import ByReference, Gap, Pointer
from .stack_fixtures import reflection_adapters


def _recorder(target):
    # Dead-register proofs affect individual plans, never the compiled stub.
    # Inherited interface fixtures are declared once for the whole batch.
    args = [{k: v for k, v in arg.items() if k != "unobservable"} for arg in target["args"]]
    return dict({k: v for k, v in target.items() if k != "interfaceFixtures"}, args=args)


class VerificationBatch:
    """One immutable input snapshot. Each verify() starts fresh native and CLR hosts."""

    isolated_initializers = True

    def __init__(self, manifest, expected_manifest, run, methods, output, *, observe=(), address_fixtures=False,
                 interfaces=()):
        self.source = _load_inputs(manifest, expected_manifest, run)
        cases = self.source.cases
        cases.boundary_mode = True
        cases.address_fixtures = address_fixtures
        # Compute this large lookup once before copying Cases for individual plans.
        if methods:
            _ = cases.field_owners
        self.lock = Lock()
        self.owners = {}
        self.targets = {}
        bindings = {}
        for mid in sorted(set(methods)):
            if type(mid) is not int or mid not in cases.rows:
                raise ValueError("Expected generated methods in the verification batch")
            self.owners[mid] = {owner for target in cases.reachable(mid)
                                for owner in cases.rows[target].get("classInits", ())}
            # Keep site and closure budgets local. Only recorder signatures are shared.
            boundary = BoundaryCases(cases, observe)
            boundary.closure(mid)
            if self._adapted(mid):
                try:
                    bindings[mid] = cases._bind_method(mid)
                except Gap:
                    pass  # Its own plan reports the fixture limit.
            for key, target in boundary.targets.items():
                target = _recorder(target)
                if self.targets.setdefault(key, target) != target:
                    raise ValueError(f"Conflicting boundary recorder signatures for {key}")
        targets = {key: dict(target) for key, target in self.targets.items()}
        fixtures = self._declare_interfaces(interfaces)
        bundles = instrument(self.source.bundles, targets, fixture_types=fixtures)
        self.adapters = reflection_adapters(cases.layout, bundles, dict(methods=bindings, boundary=dict(targets=targets)))
        self.source.bundles.clear()
        out = new_output(output, self.source.paths)
        self.relocations = out / "relocations.json"
        write_json(self.relocations, dict(entries=sorted(cases.layout.elf.relocations.items())))
        self.relocation_hash = digest_file(self.relocations)
        self.host = _prepare_build(out / "managed", bundles)
        log = out / "dotnet-build.log"
        code = _process(self.host.compiler(), log, env=self.host.env, cwd=self.host.build, timeout=300)
        if code != 0:
            raise ValueError(f"Shared trace build failed ({code}), see {log}")
        self.assembly_hash = digest_file(self.host.dll)
        self.identity = {key: value for key, value in self.source.report.items() if key.endswith("Sha256")}
        self.identity.update(managedAssemblySha256=self.assembly_hash, relocationsSha256=self.relocation_hash,
                             dotnetSdk=self.host.dotnet["sdkVersion"],
                             verifierSha256=sha("".join(f"{p.name}:{digest_file(p)}\n"
                                                       for p in sorted(Path(__file__).parent.glob("*.py"))).encode()))
        write_json(out / "build.json", self.identity)

    def _adapted(self, mid):
        layout = self.source.cases.layout
        method = layout.methods[mid]
        kinds = [layout.signature_kind(method["returnTypeIndex"]), *(k for k, _ in layout.parameters(method, layout.signature_kind))]
        return any(isinstance(kind, Pointer) or byref_like(layout, kind.element if isinstance(kind, ByReference) else kind)
                   for kind in kinds)

    def _declare_interfaces(self, interfaces):
        """Include passive interface arguments as well as dispatch receivers."""
        cases = self.source.cases
        declared = {}
        for owner, index in interfaces:
            if not cases.layout.types[owner]["flags"] & 0x20:
                continue
            kind = owner if index is None else cases.layout.signature_kind(index)
            if (getattr(kind, "definition", kind) != owner or not cases.layout.is_ref(kind)
                    or (index is None) != (cases.layout.types[owner]["genericContainerIndex"] < 0)):
                raise Gap("Invalid interface fixture signature")
            identity = str(owner) if index is None else f"{owner}_S{index}"
            declared[identity] = object_type(cases, kind)
        return declared

    def verify(self, suite, expected_suite, output):
        suite = safe(suite)
        # Registration decoders and their memoized proofs belong to the planning thread.
        # Only subprocesses and comparisons run concurrently.
        with self.lock:
            prepared = _plan(self.source, suite=suite, expected_suite=expected_suite, assemblies=None,
                             boundary=True, relocation_hash=self.relocation_hash)
            plan = prepared[0]
            seen = set()
            for sequence in plan["sequences"]:
                owners = set()
                for step in sequence["steps"]:
                    mid = step["method"]
                    if mid not in self.owners:
                        raise ValueError("Method outside the compiled verification batch")
                    owners.update(self.owners[mid])
                if seen & owners:
                    # The host loads this sequence in a fresh collectible context.
                    # Do not carry a CLR constructor or a cached failure across sequences.
                    sequence["isolateStatics"] = True
                seen.update(owners)
            adapters = reflection_adapters(self.source.cases.layout, None, plan)
            if any(self.adapters.get(mid) != text for mid, text in adapters.items()):
                raise ValueError("A reflection adapter differs from the compiled batch")
            for key, target in plan["boundary"]["targets"].items():
                if self.targets.get(key) != _recorder(target):
                    raise ValueError(f"Boundary {key} differs from the compiled recorder")
        out = new_output(output, [*self.source.paths, suite, self.host.build])
        return _execute(self.source, prepared, self.host, out, assembly_hash=self.assembly_hash,
                        relocations=self.relocations)
