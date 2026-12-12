"""Build the public command parser from bounded command-family registrars."""

from __future__ import annotations

import argparse

from sciplot_core.cli.parser_errors import ExactArgumentParser
from sciplot_core.cli.parsers.diagnostics import register_diagnostics_commands
from sciplot_core.cli.parsers.rendering import register_rendering_commands
from sciplot_core.cli.parsers.governance import register_governance_commands
from sciplot_core.cli.parsers.data_management import register_data_management_commands
from sciplot_core.cli.parsers.batch import register_batch_commands
from sciplot_core.cli.parsers.interfaces import register_interfaces_commands
from sciplot_core.cli.parsers.project import register_project_commands
from sciplot_core.cli.parsers.plots import register_plot_commands
from sciplot_core.cli.parsers.tasks import register_task_commands
from sciplot_core.cli.parsers.rheology import register_rheology_commands
from sciplot_core.cli.parsers.composition import register_composition_commands
from sciplot_core.cli.parsers.host import register_host_commands
from sciplot_core.cli.parsers.intake import register_intake_commands
from sciplot_core.cli.parsers.quality_publication import (
    register_quality_publication_commands,
)


def build_parser(*, json_errors: bool = False) -> argparse.ArgumentParser:
    parser = ExactArgumentParser(
        prog="sciplot",
        json_errors=json_errors,
        description=(
            "Local SciPlot plotting. Use task create with the experiment rule, plot open for saved work, "
            "and plot export for delivery. Leave axes and styles automatic unless requested."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    register_task_commands(subparsers)
    register_plot_commands(subparsers)
    register_project_commands(subparsers)
    register_diagnostics_commands(subparsers)
    register_rendering_commands(subparsers)
    register_governance_commands(subparsers)
    register_data_management_commands(subparsers)
    register_batch_commands(subparsers)
    register_interfaces_commands(subparsers)
    register_rheology_commands(subparsers)
    register_composition_commands(subparsers)
    register_host_commands(subparsers)
    register_intake_commands(subparsers)
    register_quality_publication_commands(subparsers)
    internal_commands = {
        "readiness-probe",
        "openai-provider-probe",
        "data-mapping-probe",
        "automation-baseline",
        "batch",
        "app",
        "edit",
    }

    subparsers._choices_actions[:] = [
        action
        for action in subparsers._choices_actions
        if action.dest not in internal_commands
    ]

    public_commands = [
        name for name in subparsers.choices if name not in internal_commands
    ]

    subparsers.metavar = "{" + ",".join(public_commands) + "}"
    return parser
