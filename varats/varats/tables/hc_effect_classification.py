"""Table classifying the effects of hidden configurability."""

import typing as tp

import numpy as np
import pandas as pd

from varats.data.databases.hidden_configurability_database import (
    filter_baseline_rows,
    filter_for_significant_changes,
    get_all_data,
)
from varats.table.table import Table
from varats.table.table_utils import (
    dataframe_to_table,
    wrap_table_in_latex_document,
)
from varats.table.tables import TableFormat, TableGenerator
from varats.tables.hc_latex_table_constants import (
    reformat_project_column,
    sort_df_by_project_domains,
)
from varats.ts_utils.cli_util import make_cli_option

# Effect categories in the order they appear in the table
NO_IMPACT = "NI"
ALWAYS_POSITIVE = "AP"
ALWAYS_NEGATIVE = "AN"
MIXED_EFFECTS = "ME"
CATEGORIES = [NO_IMPACT, ALWAYS_POSITIVE, ALWAYS_NEGATIVE, MIXED_EFFECTS]

# Column groups of the table
OPPORTUNITIES = "Opportunities"
ALTERNATIVES = "Alternatives"

# Minimum number of significant impacts required to consider an opportunity
# or alternative as always positive/negative
MIN_IMPACTS_FOR_TREND = 3

# A setting in which mixed effects are detected is defined by the workload and
# the configuration. The metrics within such a setting are compared.
_MIXED_EFFECT_SETTING = ["binary-wl", "config_id"]


def _has_mixed_effects(sig_data: pd.DataFrame) -> bool:
    """
    Check for mixed effects.

    Check whether, within the same setting, there is a significant positive
    impact on one metric and a significant negative impact on another.

    Args:
        sig_data: significant impacts of a single configuration alternative
    """
    for _, group in sig_data.groupby(_MIXED_EFFECT_SETTING):
        means = group["value_relative_mean"]
        if (means > 0).any() and (means < 0).any():
            return True
    return False


def _classify_trend(sig_data: pd.DataFrame) -> str | None:
    """Classify significant impacts as always positive/negative, if any."""
    if len(sig_data) < MIN_IMPACTS_FOR_TREND:
        return None
    means = sig_data["value_relative_mean"]
    if (means > 0).all():
        return ALWAYS_POSITIVE
    if (means < 0).all():
        return ALWAYS_NEGATIVE
    return None


def classify_alternatives(project_data: pd.DataFrame) -> pd.DataFrame:
    """
    Classify every configuration alternative of a project.

    Each alternative is assigned at most one category:
    - NI: no significant impact in any setting and metric
    - AP: at least ``MIN_IMPACTS_FOR_TREND`` significant impacts, all positive
    - AN: at least ``MIN_IMPACTS_FOR_TREND`` significant impacts, all negative
    - ME: a significant positive and a significant negative impact on
      different metrics within the same setting (workload and configuration)
    Alternatives matching none of the categories are classified as ``None``.

    Returns:
        dataframe with columns config_opportunity, variation, and category
    """
    sig_data = filter_for_significant_changes(project_data)

    rows = []
    for (co, ca), _ in project_data.groupby(
        ["config_opportunity", "variation"]
    ):
        ca_sig_data = sig_data[
            (sig_data["config_opportunity"] == co)
            & (sig_data["variation"] == ca)
        ]

        if ca_sig_data.empty:
            category = NO_IMPACT
        elif _has_mixed_effects(ca_sig_data):
            category = MIXED_EFFECTS
        else:
            category = _classify_trend(ca_sig_data)

        rows.append(
            {"config_opportunity": co, "variation": ca, "category": category}
        )

    return pd.DataFrame(
        rows, columns=["config_opportunity", "variation", "category"]
    )


def classify_opportunities(project_data: pd.DataFrame) -> pd.DataFrame:
    """
    Classify every configuration opportunity of a project.

    Each opportunity is assigned at most one category:
    - NI: no significant impact for any of its alternatives
    - AP: at least ``MIN_IMPACTS_FOR_TREND`` significant impacts, all positive
    - AN: at least ``MIN_IMPACTS_FOR_TREND`` significant impacts, all negative
    - ME: significant impacts that are neither all positive nor all negative
    Opportunities matching none of the categories (i.e., fewer than
    ``MIN_IMPACTS_FOR_TREND`` significant impacts, all with the same sign) are
    classified as ``None``.

    Returns:
        dataframe with columns config_opportunity and category
    """
    sig_data = filter_for_significant_changes(project_data)

    rows = []
    for co in project_data["config_opportunity"].unique():
        co_sig_data = sig_data[sig_data["config_opportunity"] == co]
        means = co_sig_data["value_relative_mean"]

        if co_sig_data.empty:
            category = NO_IMPACT
        elif (means > 0).any() and (means < 0).any():
            category = MIXED_EFFECTS
        else:
            category = _classify_trend(co_sig_data)

        rows.append({"config_opportunity": co, "category": category})

    return pd.DataFrame(rows, columns=["config_opportunity", "category"])


def _count_categories(classification: pd.DataFrame) -> dict[str, int]:
    counts = classification["category"].value_counts()
    result = {"total": len(classification)}
    result.update({cat: int(counts.get(cat, 0)) for cat in CATEGORIES})
    return result


class HCEffectClassificationTable(Table, table_name="hc_effect_classification"):
    """
    Overview of the classification of effects of hidden configurability.

    For each subject system, we report how many configuration opportunities
    and how many configuration alternatives have
    - no significant effects (NI),
    - always positive effects (AP),
    - always negative effects (AN),
    - mixed, i.e., positive and negative, effects (ME).
    In addition, we report the total number of opportunities/alternatives
    and, unless disabled with ``--no-total``, a total row summing up all
    subject systems.
    """

    @staticmethod
    def _compute_counts() -> pd.DataFrame:
        data = filter_baseline_rows(get_all_data())
        data = data.copy()
        data["value_relative_mean"] = data["value_relative"].apply(np.mean)

        columns = pd.MultiIndex.from_product(
            [[OPPORTUNITIES, ALTERNATIVES], ["total", *CATEGORIES]]
        )

        rows = {}
        for project in data["project"].unique():
            project_data = data[data["project"] == project]

            alternatives = classify_alternatives(project_data)
            opportunities = classify_opportunities(project_data)

            row = {}
            for group, classification in [
                (OPPORTUNITIES, opportunities),
                (ALTERNATIVES, alternatives),
            ]:
                for key, value in _count_categories(classification).items():
                    row[(group, key)] = value
            rows[project] = row

        df = pd.DataFrame.from_dict(rows, orient="index", columns=columns)
        df.index.name = "project"
        return df.astype(int)

    def tabulate(self, table_format: TableFormat, wrap_table: bool) -> str:
        """Main table logic."""
        df = self._compute_counts().reset_index()
        df = sort_df_by_project_domains(df, "project").set_index("project")

        show_total = not self.table_kwargs.get("no_total", False)
        if show_total:
            df.loc["Total"] = df.sum()

        kwargs: dict[str, tp.Any] = {}
        if table_format.is_latex():
            df = reformat_project_column(df)
            df = df.rename(columns={"total": r"$\Sigma$"}, level=1)
            df.index.name = None
            df.columns.names = [None, None]

            kwargs["hrules"] = True
            kwargs["multicol_align"] = "c"
            kwargs["column_format"] = "l" + "r" * len(df.columns)
            kwargs["label"] = "tab:hc_effect_classification"
            kwargs["caption"] = (
                r"Classification of the effects of configuration opportunities"
                r" and configuration alternatives per subject system. We "
                r"report the total number ($\Sigma$) and the number of "
                r"opportunities/alternatives without any significant effect "
                r"(NI), with only positive effects (AP), with only negative "
                r"effects (AN), and with mixed effects (ME). An opportunity "
                r"has mixed effects if it has both positive and negative "
                r"effects. An alternative has mixed effects if it has a "
                r"positive effect on one metric and a negative effect on "
                r"another metric in the same setting. For AP and AN, we require"
                rf" at least {MIN_IMPACTS_FOR_TREND} significant effects."
            )

            table = dataframe_to_table(df, table_format, **kwargs)

            if show_total:
                # Separate the total row from the subject systems
                table = table.replace("\nTotal &", "\n\\midrule\nTotal &", 1)
            if wrap_table:
                # Wrap only after the post-processing above
                table = wrap_table_in_latex_document(table)
            return table

        # Flatten the column multi-index for non-LaTeX formats
        df.columns = [
            f"{'CO' if group == OPPORTUNITIES else 'CA'} {cat}"
            for group, cat in df.columns
        ]
        df.index.name = "Project"
        return dataframe_to_table(
            df, table_format, wrap_table=wrap_table, **kwargs
        )


class HCEffectClassificationTableGenerator(
    TableGenerator,
    generator_name="hc_effect_classification",
    options=[
        make_cli_option(
            "--no-total",
            is_flag=True,
            default=False,
            help="Do not add a total row summing up all subject systems.",
        ),
    ],
):
    """Generator for the HCEffectClassificationTable."""

    def generate(self) -> list[Table]:
        """Generate the table."""
        return [
            HCEffectClassificationTable(self.table_config, **self.table_kwargs)
        ]
