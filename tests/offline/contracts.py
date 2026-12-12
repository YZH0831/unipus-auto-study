"""Only a named contract violation may be reported as an expected failure."""
import pytest


class ContractViolation(AssertionError):
    """A known, narrowly identified discrepancy, never a fixture error."""


def known(ref, reason):
    def decorate(test):
        test = pytest.mark.known_defect(ref)(test)
        return pytest.mark.xfail(
            raises=ContractViolation, strict=True, reason=f"{ref} {reason}"
        )(test)
    return decorate


def require(condition, explanation):
    if not condition:
        raise ContractViolation(explanation)
