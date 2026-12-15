"""Table showing the distribution of the shares of significant alternatives."""

import numpy as np
import pandas as pd

from varats.plots.significant_distribution_plot import load_significant_shares
from varats.table.table import Table
from varats.table.table_utils import (
    dataframe_to_table,
    wrap_table_in_latex_document,
)
from varats.table.tables import TableFormat, TableGenerator
from varats.tables.hc_latex_table_constants import (
    TOTAL_LABEL,
    add_latex_total_rule,
    format_latex_percent,
    get_project_display_name,
    get_project_domain,
    html_table_styles,
    reformat_project_column,
    sort_df_by_project_domains,
)
from varats.ts_utils.cli_util import make_cli_option

COMBINATIONS = "Combinations"
BUCKET_HEADER = "Share of significant alternatives"

# Size of the buckets in percent
BUCKET_SIZE = 10
NUM_BUCKETS = 100 // BUCKET_SIZE

BUCKET_LABELS = [
    f"{lower}\u2013{lower + BUCKET_SIZE}%"
    for lower in range(0, 100, BUCKET_SIZE)
]


def count_shares_per_bucket(shares: pd.Series) -> list[int]:
    """
    Count how many shares (as fractions) fall into each bucket.

    The upper bounds of the buckets are inclusive, the lower bounds are
    exclusive. Only the first bucket also contains shares of exactly 0.
    """
    # Round to not move shares on a bound to the next bucket due to floating
    # point errors
    buckets = np.ceil((shares * NUM_BUCKETS).round(9)).clip(lower=1) - 1
    return np.bincount(buckets.astype(int), minlength=NUM_BUCKETS).tolist()


class HCSignificantAltsShareTable(
    Table, table_name="hc_significant_alts_share"
):
    """
    Distribution of the shares of significant alternatives per subject system.

    Uses the same data as the ``hc_significant_alts_share`` plot: for each
    combination of configuration opportunity and execution setting (i.e.,
    workload, metric, and configuration), the share of alternatives that differ
    significantly from the baseline.

    For each subject system, we report:
    - The domain of the subject system
    - The number of combinations
    - The percentage of combinations whose share of significant alternatives
      falls into each 10% bucket, such that each row sums up to 100%

    With ``--show-total``, a total row pooling the combinations of all subject
    systems is added, which corresponds to the "All Domains" part of the plot.
    """

    @staticmethod
    def _compute_counts() -> pd.DataFrame:
        rows = []
        for project, data in load_significant_shares().groupby("project"):
            counts = count_shares_per_bucket(data["share"])
            rows.append(
                {
                    "project": project,
                    COMBINATIONS: len(data),
                    **dict(zip(BUCKET_LABELS, counts)),
                }
            )
        return pd.DataFrame(rows)

    @staticmethod
    def _to_latex(
        df: pd.DataFrame,
        table_format: TableFormat,
        show_total: bool,
        wrap_table: bool,
    ) -> str:
        df[BUCKET_LABELS] = df[BUCKET_LABELS].map(
            lambda share: format_latex_percent(share, ".1f")
        )
        df = reformat_project_column(df)
        df.index.name = None
        # Center all headers over their columns
        df.columns = [
            rf"\multicolumn{{1}}{{c}}{{{header}}}"
            for header in (
                "Domain",
                COMBINATIONS,
                *(
                    label.replace("\u2013", "--").replace("%", r"\,\%")
                    for label in BUCKET_LABELS
                ),
            )
        ]

        table = dataframe_to_table(
            df,
            table_format,
            hrules=True,
            column_format="llr" + "r" * NUM_BUCKETS,
            label="tab:hc_significant_alts_share",
            caption=r"Distribution of the shares of significant alternatives."
            r" For each combination of configuration opportunity and execution"
            r" setting, we compute the share of alternatives that differ"
            r" significantly from the baseline ($p < 0.05$). For each subject"
            r" system, we report the number of combinations and the percentage"
            r" of them whose share falls into each bucket. Upper bounds of the"
            r" buckets are inclusive.",
        )
        # The buckets are preceded by project, domain, and combinations
        table = table.replace(
            "\\toprule\n",
            "\\toprule\n"
            rf" & & & \multicolumn{{{NUM_BUCKETS}}}{{c}}{{{BUCKET_HEADER}}} \\"
            "\n"
            rf"\cmidrule(lr){{4-{3 + NUM_BUCKETS}}}"
            "\n",
            1,
        )
        if show_total:
            table = add_latex_total_rule(table)
        if wrap_table:
            # Wrap only after inserting the rules
            table = wrap_table_in_latex_document(table, landscape=True)
        return table

    @staticmethod
    def _to_html(
        df: pd.DataFrame,
        table_format: TableFormat,
        show_total: bool,
        wrap_table: bool,
    ) -> str:
        df.index = [get_project_display_name(p) for p in df.index]
        # The first levels must differ, as pandas would merge them otherwise
        df.columns = pd.MultiIndex.from_tuples(
            [
                ("", "Domain"),
                (" ", COMBINATIONS),
                *((BUCKET_HEADER, label) for label in BUCKET_LABELS),
            ]
        )
        style = (
            df.style.format("{:.1%}", subset=[BUCKET_HEADER])
            .set_uuid("hc_significant_alts_share")
            .set_table_styles(
                html_table_styles(
                    [1, 2], total_row=len(df.index) - 1 if show_total else None
                )
            )
            .set_caption(
                "<b>Distribution of the shares of significant alternatives per "
                "subject system.</b> "
                "For each combination of configuration opportunity and "
                "execution setting, we compute the share of alternatives that "
                "differ significantly from the baseline (p &lt; 0.05). "
                f"{COMBINATIONS}: number of combinations; remaining columns: "
                "percentage of combinations whose share falls into the "
                "respective bucket. Upper bounds of the buckets are inclusive."
            )
        )
        return dataframe_to_table(
            df, table_format, style=style, doctype_html=wrap_table
        )

    def tabulate(self, table_format: TableFormat, wrap_table: bool) -> str:
        """Tabulates the distribution of shares of significant alternatives."""
        df = sort_df_by_project_domains(
            self._compute_counts(), "project"
        ).set_index("project")

        show_total = self.table_kwargs.get("show_total", False)
        if show_total:
            df.loc[TOTAL_LABEL] = df.sum()
        df[BUCKET_LABELS] = df[BUCKET_LABELS].div(
            df[COMBINATIONS], axis="index"
        )
        df.insert(
            0,
            "Domain",
            [
                "" if p == TOTAL_LABEL else get_project_domain(p)
                for p in df.index
            ],
        )

        if table_format.is_latex():
            return self._to_latex(df, table_format, show_total, wrap_table)
        if table_format.is_html():
            return self._to_html(df, table_format, show_total, wrap_table)

        df[BUCKET_LABELS] = (df[BUCKET_LABELS] * 100).round(1)
        df.index = df.index.map(get_project_display_name)
        df.index.name = "Project"
        return dataframe_to_table(df, table_format, wrap_table=wrap_table)


class HCSignificantAltsShareTableGenerator(
    TableGenerator,
    generator_name="hc_significant_alts_share",
    options=[
        make_cli_option(
            "--show-total",
            is_flag=True,
            default=False,
            help="Add a total row pooling all subject systems.",
        ),
    ],
):
    """Generator for the table of shares of significant alternatives."""

    def generate(self) -> list[Table]:
        """Generates the table of shares of significant alternatives."""
        return [
            HCSignificantAltsShareTable(self.table_config, **self.table_kwargs)
        ]
