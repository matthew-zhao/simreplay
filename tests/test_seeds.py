import pytest

from simreplay.seeds import SeedDeriver


def test_seed_derivation_is_named_and_call_order_independent() -> None:
    first = SeedDeriver(b'a' * 32)
    second = SeedDeriver(b'a' * 32)

    seed_a = first.derive(('cohort-1', 'episode-1', 'outcomes'))
    seed_b = first.derive(('cohort-1', 'episode-1', 'rendering'))

    assert seed_a == second.derive(('cohort-1', 'episode-1', 'outcomes'))
    assert seed_b == second.derive(('cohort-1', 'episode-1', 'rendering'))
    assert seed_a != seed_b
    assert seed_a.bit_length() > 64
    assert first.root_commitment == second.root_commitment


def test_generic_seed_identity_is_not_truncated_to_engine_sized_state() -> None:
    deriver = SeedDeriver(b'a' * 32)
    # These scopes collided under the previous 31-bit truncation.
    assert deriver.derive(('collision-audit', '48344')) != deriver.derive(('collision-audit', '82959'))


def test_seed_root_and_scope_are_validated() -> None:
    with pytest.raises(ValueError, match='32 bytes'):
        SeedDeriver(b'too short')
    deriver = SeedDeriver(b'a' * 32)
    with pytest.raises(ValueError, match='empty'):
        deriver.derive(())
    with pytest.raises(ValueError, match='NUL'):
        deriver.derive(('bad\x00scope',))
