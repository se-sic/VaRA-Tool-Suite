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
    format_latex_percent,
    get_project_display_name,
    get_project_domain,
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

# Label of the row summing up all subject systems
TOTAL = "Total"

# Suffix of the columns containing the relative share of a category
SHARE_SUFFIX = " %"

# Minimum number of significant impacts required to consider an opportunity
# or alternative as always positive/negative
MIN_IMPACTS_FOR_TREND = 3


_HTML_TABLE_CSS = (
    "border-collapse: collapse; "
    "font-family: -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; "
    "font-size: 0.9rem; margin: 1em 0;"
)
_HTML_CAPTION_CSS = (
    "caption-side: top; text-align: left; max-width: 52em; "
    "padding-bottom: 0.75em; line-height: 1.4;"
)


def _html_caption(show_shares: bool) -> str:
    """Caption of the HTML table, including a legend of the categories."""
    caption = (
        "<b>Classification of the effects of configuration opportunities and "
        "configuration alternatives per subject system.</b> "
        "&Sigma;: total number; "
        "NI: no significant effect; "
        "AP: only positive effects; "
        "AN: only negative effects; "
        "IE: inconsistent effects. "
        f"For AP and AN, we require at least {MIN_IMPACTS_FOR_TREND} "
        "significant effects. Inconsistent effects comprise all other "
        "opportunities/alternatives, i.e., those whose significant effects "
        "point in both directions or are too few to establish a consistent "
        "direction. The total number of opportunities comprises all defined "
        "opportunities, including those without measurements (e.g., due to"
        " failed testsuites or crashed during benchmarking)."
    )
    if show_shares:
        caption += (
            " Shares in parentheses are relative to the respective total "
            "number (&Sigma;). As this includes opportunities without "
            "measurements, the shares of opportunities do not necessarily "
            "add up to 100%."
        )
    return caption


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


def _compute_shares(counts: pd.DataFrame) -> pd.DataFrame:
    """
    Compute the share of each category relative to the total of its group.

    Returns:
        dataframe with the same index as ``counts`` and one column per group
        and category; shares are nan if the total of the group is 0
    """
    shares = {}
    for group in (OPPORTUNITIES, ALTERNATIVES):
        total = counts[(group, "total")]
        for cat in CATEGORIES:
            shares[(group, cat)] = counts[(group, cat)] / total.where(total > 0)
    return pd.DataFrame(shares)


def _insert_share_columns(
    counts: pd.DataFrame,
    shares: pd.DataFrame,
    format_share: tp.Callable[[float], tp.Any],
) -> pd.DataFrame:
    """Insert a column with the formatted shares after each category column."""
    columns = {}
    for group, key in counts.columns:
        columns[(group, key)] = counts[(group, key)]
        if key in CATEGORIES:
            columns[(group, key + SHARE_SUFFIX)] = shares[(group, key)].map(
                format_share
            )
    return pd.DataFrame(columns)


def _format_html_cell(count: int, share: float) -> str:
    """Format a count and its share such that both align across rows."""
    if pd.isna(share):
        return str(count)
    percentage = f"({share * 100:.1f}%)"
    # Pad with figure spaces, which are as wide as a (tabular) digit
    padding = "\u2007" * (len("(100.0%)") - len(percentage))
    return f"{count} {padding}{percentage}"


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

    With ``--show-shares``, the number of opportunities/alternatives in each
    category is accompanied by its share relative to the total number.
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

    @staticmethod
    def _to_latex(
        df: pd.DataFrame,
        table_format: TableFormat,
        show_total: bool,
        show_shares: bool,
        wrap_table: bool,
    ) -> str:
        group_format = "r" * (1 + len(CATEGORIES))
        shares_caption = ""
        if show_shares:
            df = _insert_share_columns(
                df,
                _compute_shares(df),
                lambda share: (
                    ""
                    if pd.isna(share)
                    else f"({format_latex_percent(share, '.1f')})"
                ),
            )
            # Count and share are separated by a normal space
            group_format = "r" + r"r@{\ }r" * len(CATEGORIES)
            shares_caption = (
                r" Shares in parentheses are relative to the respective total "
                r"number ($\Sigma$). As this includes opportunities without "
                r"measurements, the shares of opportunities do not "
                r"necessarily add up to 100\,\%."
            )

        df = reformat_project_column(df)
        df = df.rename(columns={"total": r"$\Sigma$"}, level=1)
        df.index.name = None
        df.columns.names = [None, None]

        table = dataframe_to_table(
            df,
            table_format,
            hrules=True,
            multicol_align="c",
            column_format="l" + group_format * 2,
            label="tab:hc_effect_classification",
            caption=r"Classification of the effects of configuration "
            r"opportunities and configuration alternatives per subject "
            r"system. We report the total number ($\Sigma$) and the number "
            r"of opportunities/alternatives without any significant effect "
            r"(NI), with only positive effects (AP), with only negative "
            r"effects (AN), and with inconsistent effects (IE). For AP and"
            rf" AN, we require at least {MIN_IMPACTS_FOR_TREND} "
            r"significant effects. Inconsistent effects comprise all "
            r"other opportunities/alternatives, i.e., those whose "
            r"significant effects point in both directions or are too "
            r"few to establish a consistent direction. The total number "
            r"of opportunities comprises all defined opportunities, "
            r"including those without measurements (e.g., due to failed "
            r"testsuites or crashed during benchmarking)." + shares_caption,
        )

        if show_shares:
            # Let the category names span the count and share columns
            for cat in CATEGORIES:
                table = table.replace(
                    f"& {cat} & {cat}{SHARE_SUFFIX} ",
                    rf"& \multicolumn{{2}}{{c}}{{{cat}}} ",
                )

        if show_total:
            # Separate the total row from the subject systems
            table = table.replace("\nTotal &", "\n\\midrule\nTotal &", 1)
        if wrap_table:
            # Wrap only after the post-processing above. With shares, the table
            # is too wide for portrait mode.
            table = wrap_table_in_latex_document(table, landscape=show_shares)
        return table

    @staticmethod
    def _to_html(
        df: pd.DataFrame,
        table_format: TableFormat,
        show_total: bool,
        show_shares: bool,
        wrap_table: bool,
    ) -> str:
        if show_shares:
            shares = _compute_shares(df)
            df = df.astype(object)
            for col in shares.columns:
                df[col] = [
                    _format_html_cell(count, share)
                    for count, share in zip(df[col], shares[col])
                ]

        projects = [p for p in df.index if p != TOTAL]
        domains = {p: get_project_domain(p) for p in projects}
        df = df.rename(columns={"total": "\u03a3"}, level=1)
        df.insert(0, ("", "Domain"), [domains.get(p, "") for p in df.index])
        df.index = [get_project_display_name(p) for p in df.index]
        df.columns.names = [None, None]

        # Column positions of the first column of each group (for separators)
        group_starts = [
            df.columns.get_loc((group, "\u03a3"))
            for group in (OPPORTUNITIES, ALTERNATIVES)
        ]
        styles: list[dict[str, tp.Any]] = [
            {"selector": "", "props": _HTML_TABLE_CSS},
            {"selector": "caption", "props": _HTML_CAPTION_CSS},
            {
                "selector": "th, td",
                "props": "padding: 0.25em 0.6em; white-space: nowrap;",
            },
            {
                "selector": "thead tr:first-child th",
                "props": "border-top: 2px solid #333;",
            },
            {
                "selector": "thead tr:last-child th",
                "props": "border-bottom: 1px solid #333;",
            },
            {"selector": "th.col_heading", "props": "text-align: center;"},
            {"selector": "th.row_heading", "props": "text-align: left;"},
            {
                "selector": "td",
                "props": "text-align: right; "
                "font-variant-numeric: tabular-nums;",
            },
            # Domain column (header and cells) is text, not numbers
            {
                "selector": "td.col0, th.col_heading.col0",
                "props": "text-align: left;",
            },
            {
                "selector": "tbody tr:nth-child(even)",
                "props": "background-color: #f4f4f4;",
            },
            {
                "selector": "tbody tr:last-child th, tbody tr:last-child td",
                "props": "border-bottom: 2px solid #333;",
            },
        ]
        for col in group_starts:
            styles.append(
                {
                    "selector": f".col{col}",
                    "props": "border-left: 1px solid #999;",
                }
            )
        if show_total:
            total_row = len(df.index) - 1
            styles.append(
                {
                    "selector": f"th.row{total_row}, td.row{total_row}",
                    "props": "font-weight: bold; border-top: 1px solid #333;",
                }
            )

        style = (
            df.style.set_uuid("hc_effect_classification")
            .set_table_styles(styles)
            .set_caption(_html_caption(show_shares))
        )
        return dataframe_to_table(
            df, table_format, style=style, doctype_html=wrap_table
        )

    def tabulate(self, table_format: TableFormat, wrap_table: bool) -> str:
        """Main table logic."""
        df = self._compute_counts().reset_index()
        df = sort_df_by_project_domains(df, "project").set_index("project")

        show_total = not self.table_kwargs.get("no_total", False)
        if show_total:
            df.loc[TOTAL] = df.sum()
        show_shares = self.table_kwargs.get("show_shares", False)

        if table_format.is_latex():
            return self._to_latex(
                df, table_format, show_total, show_shares, wrap_table
            )
        if table_format.is_html():
            return self._to_html(
                df, table_format, show_total, show_shares, wrap_table
            )

        if show_shares:
            df = _insert_share_columns(
                df, _compute_shares(df), lambda share: round(share * 100, 1)
            )

        # Flatten the column multi-index for other (plain-text) formats
        df.columns = [
            f"{'CO' if group == OPPORTUNITIES else 'CA'} {cat}"
            for group, cat in df.columns
        ]
        df.index.name = "Project"
        return dataframe_to_table(df, table_format, wrap_table=wrap_table)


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
        make_cli_option(
            "--show-shares",
            is_flag=True,
            default=False,
            help="Show the share relative to the total number next to the "
            "number of opportunities/alternatives in each category.",
        ),
    ],
):
    """Generator for the HCEffectClassificationTable."""

    def generate(self) -> list[Table]:
        """Generate the table."""
        return [
            HCEffectClassificationTable(self.table_config, **self.table_kwargs)
        ]
