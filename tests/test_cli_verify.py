"""Phase 3: `extracteval verify` runs the typed pipeline."""

import pytest

from extracteval.cli import main


def test_verify_invoices(capsys):
    assert main(["verify", "tasks/invoices.yaml"]) == 0
    out = capsys.readouterr().out
    assert "EXACT MATCH" in out
    assert "review queue" in out
    assert "errors escaped: 0" in out


def test_verify_rejects_unknown_provider(capsys):
    from extracteval.errors import UnknownProviderError

    with pytest.raises(UnknownProviderError):
        main(["verify", "tasks/invoices.yaml", "--provider", "nope"])
