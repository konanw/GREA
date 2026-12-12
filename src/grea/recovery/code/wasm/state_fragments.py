"""Source-bound state member preparation; no invented owner types or inheritance."""
from functools import lru_cache

from grea.recovery.code.wasm.state_fragment_calls import CallMethods
from grea.recovery.code.wasm.state_fragment_events import EventMethods
from grea.recovery.code.wasm.state_fragment_generics import GenericMethods
from grea.recovery.code.wasm.state_fragment_inputs import InputSteps
from grea.recovery.code.wasm.state_fragment_layouts import LayoutMethods
from grea.recovery.code.wasm.state_fragment_methods import MethodSteps, recheck_narrow_frame_layout
from grea.recovery.code.wasm.state_fragment_types import TypeMethods


class _Prepare(InputSteps, MethodSteps, LayoutMethods, TypeMethods, CallMethods, EventMethods, GenericMethods):
    """State of one prepare() call. Its former local variables that nested functions used are
    attributes, and its former nested functions are methods (a mechanical conversion; behavior is
    unchanged). Each call builds a new instance, so caches and state never outlive the call."""

    def __init__(self, args, spec, receiver_owners):
        self.args, self.spec, self.receiver_owners = args, spec, receiver_owners
        # Fresh caches per call, as the nested functions had.
        for name, size in (
                ('enum_layout', None),
                ('compact_value_size', 512),
                ('unique_table_entry', 4096),
                ('initializer_alias', 2048),
                ('frame_transfer', 4096),
                ('frame_transfer_slot', 4096),
                ('member_copy_helper', 4096),
                ('array_store_native', 1024),
                ('frame_zero', 4096),
                ('aggregate_result_storage', 1024),
                ('result_getters', 4096),
                ('writable_float_properties', 1024),
                ('scalar_payload_getters', 1024),
                ('scalar_payload_conversions', 1024),
                ('runtime_helper_alias', 4096),
                ('static_fields_for', 1024),
                ('instance_slots', 2048),
                ('zero_field_range', 512),
                ('zero_closed_field', 512),
                ('instance_accessor', 8192),
                ('nonnull_receiver_factory', 512),
                ('interface_lookup_witness', 256),
                ('nullable_frame_parameter', 256),
                ('delegate_signature', 4096),
                ('nullable_boolean_store', 1024),
                ('wide_nullable_field', 1024),
                ('copy_member', 4096),
                ('whole_member_transfer', 4096),
                ('member_to_frame', 4096),
                ('packed_field_accessor', 4096),
                ('static_table_words', 256),
                ('closed_switch_stores', 1),
                ('sparse_table_words', 256),
                ('initial_table', 128),
                ('registered_table_readers', 128),
                ('source_memory', None),
                ('event_cast', 128),
                ('store_constructors', 4096),
                ('projected_context', 1024),
                ('array_members', 1024),
                ('unused_word_argument', 4096),
        ):
            setattr(self, name, lru_cache(maxsize=size)(getattr(self, name)))


def prepare(args,spec,*,receiver_owners=None):
    self = _Prepare(args, spec, receiver_owners)
    self.load_inputs()
    self.bind_owners_and_slots()
    self.bind_runtime_helpers()
    self.bind_exceptions()
    self.bind_code_registration()
    self.lower_methods()
    return self.write_outputs()
