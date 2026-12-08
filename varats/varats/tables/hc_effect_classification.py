"""Table classifying the effects of hidden configurability."""

import typing as tp

import numpy as np
import pandas as pd

from varats.data.databases.hidden_configurability_database import (
    filter_baseline_rows,
    filter_for_significant_changes,
    get_all_data,
    get_num_config_opportunities,
)
from varats.project.project_util import get_project_cls_by_name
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
INCONSISTENT_EFFECTS = "IE"
CATEGORIES = [NO_IMPACT, ALWAYS_POSITIVE, ALWAYS_NEGATIVE, INCONSISTENT_EFFECTS]

# Column groups of the table
OPPORTUNITIES = "Opportunities"
ALTERNATIVES = "Alternatives"

# Minimum number of significant impacts required to consider an opportunity
# or alternative as always positive/negative
MIN_IMPACTS_FOR_TREND = 3


def _classify(sig_data: pd.DataFrame) -> str:
    """
    Classify the significant impacts of an opportunity or alternative.

    The categories are:
    - NI: no significant impact
    - AP: at least ``MIN_IMPACTS_FOR_TREND`` significant impacts, all positive
    - AN: at least ``MIN_IMPACTS_FOR_TREND`` significant impacts, all negative
    - IE: all others, i.e., significant impacts that are not consistently
      positive or negative. Either the impacts point in both directions, or
      there are too few impacts to establish a consistent direction.

    Args:
        sig_data: significant impacts of a single opportunity or alternative
    """
    if sig_data.empty:
        return NO_IMPACT
    means = sig_data["value_relative_mean"]
    if len(sig_data) >= MIN_IMPACTS_FOR_TREND:
        if (means > 0).all():
            return ALWAYS_POSITIVE
        if (means < 0).all():
            return ALWAYS_NEGATIVE
    return INCONSISTENT_EFFECTS


def classify_alternatives(project_data: pd.DataFrame) -> pd.DataFrame:
    """
    Classify every configuration alternative of a project.

    See ``_classify`` for the categories.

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
        rows.append(
            {
                "config_opportunity": co,
                "variation": ca,
                "category": _classify(ca_sig_data),
            }
        )

    return pd.DataFrame(
        rows, columns=["config_opportunity", "variation", "category"]
    )


def classify_opportunities(project_data: pd.DataFrame) -> pd.DataFrame:
    """
    Classify every (measured) configuration opportunity of a project.

    See ``_classify`` for the categories.

    Returns:
        dataframe with columns config_opportunity and category
    """
    sig_data = filter_for_significant_changes(project_data)

    rows = [
        {
            "config_opportunity": co,
            "category": _classify(
                sig_data[sig_data["config_opportunity"] == co]
            ),
        }
        for co in project_data["config_opportunity"].unique()
    ]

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
    - inconsistent effects (IE), i.e., all others.
    In addition, we report the total number of opportunities (as defined by
    the patches of each project) and alternatives and, unless disabled with
    ``--no-total``, a total row summing up all subject systems.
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
            # The defined patches are the source of truth for the total
            # number of opportunities (including unmeasured ones)
            row[(OPPORTUNITIES, "total")] = get_num_config_opportunities(
                get_project_cls_by_name(project)
            )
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
                r"effects (AN), and with inconsistent effects (IE). For AP and"
                rf" AN, we require at least {MIN_IMPACTS_FOR_TREND} "
                r"significant effects. Inconsistent effects comprise all "
                r"other opportunities/alternatives, i.e., those whose "
                r"significant effects point in both directions or are too "
                r"few to establish a consistent direction. The total number "
                r"of opportunities comprises all defined opportunities, "
                r"including those without measurements."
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
