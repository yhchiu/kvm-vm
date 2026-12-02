"""Seed a version-1 state record without publishing native provisioning.

Native cutover makes save_state require a defined domain and write state v2.
Fixtures that simulate an existing legacy VM must keep the pre-cutover record
so legacy reinstall, snapshot, and maintenance stay covered after the gate opens.
The caller's cutover flag is restored.
"""


def seed_legacy_state(module, *args, **kwargs):
    flag = module.NATIVE_CUTOVER_ENABLED
    module.NATIVE_CUTOVER_ENABLED = False
    try:
        module.save_state(*args, **kwargs)
    finally:
        module.NATIVE_CUTOVER_ENABLED = flag
