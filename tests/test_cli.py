from segue import config
from segue.cli import STAGES, build_parser, main


def test_every_stage_parses():
    parser = build_parser()
    for stage in STAGES:
        assert parser.parse_args([stage, "liminal"]).stage == stage


def test_unbuilt_stage_exits_nonzero():
    assert main(["ingest", "liminal"]) == 2


def test_defaults_load():
    settings = config.load()
    assert settings["order"]["park_over_minutes"] == 15
    assert settings["measure"]["edge_seconds"] == 20
