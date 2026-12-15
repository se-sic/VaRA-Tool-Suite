"""Table showing the effect sizes of significant performance impacts."""

import pandas as pd

from varats.data.databases.hidden_configurability_database import (
    EffectSize,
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
    TOTAL_LABEL,
    add_latex_total_rule,
    get_project_display_name,
    get_project_domain,
    html_table_styles,
    reformat_project_column,
    sort_df_by_project_domains,
)
from varats.ts_utils.cli_util import make_cli_option

MEASUREMENTS = "Measurements"
NUM_SIGNIFICANT = "Significant Effects"

# Smaller effects are never considered significant, see
# filter_for_significant_changes
EFFECT_SIZE_COLUMNS = {
    es: es.name.replace("_", " ").title()
    for es in EffectSize
    if es >= EffectSize.SMALL
}


_HTML_CAPTION = (
    "<b>Effect sizes of the significant performance changes per subject "
    "system.</b> "
    f"{MEASUREMENTS}: total number of measurements; "
    f"{NUM_SIGNIFICANT}: number of significant effects; "
    f"{', '.join(EFFECT_SIZE_COLUMNS.values())}: number of significant effects "
    "in the respective effect size category."
)


class HCEffectSizesTable(Table, table_name="hc_effect_sizes"):
    """
    Significant performance impacts by effect size and subject system.

    For each subject system, we report:
    - The domain of the subject system
    - The total number of measurements
    - The number of significant effects
    - The number of significant effects per effect size category

    With ``--show-total``, a total row summing up all subject systems is added.
    """

    @staticmethod
    def _compute_counts() -> pd.DataFrame:
        data = filter_baseline_rows(get_all_data())

        rows = []
        for project, project_data in data.groupby("project"):
            effect_sizes = filter_for_significant_changes(project_data)[
                "effect_size"
            ]
            row = {
                "project": project,
                MEASUREMENTS: len(project_data),
                NUM_SIGNIFICANT: len(effect_sizes),
            }
            for effect_size, column in EFFECT_SIZE_COLUMNS.items():
                row[column] = int((effect_sizes == effect_size).sum())
            rows.append(row)

        return pd.DataFrame(rows)

    @staticmethod
    def _to_latex(
        df: pd.DataFrame,
        table_format: TableFormat,
        show_total: bool,
        wrap_table: bool,
    ) -> str:
        df = reformat_project_column(df)
        df.index.name = None
        # Half spaces as thousands separators
        counts = df.columns.drop("Domain")
        df[counts] = df[counts].map(lambda x: f"{x:,}".replace(",", r"\,"))
        df = df.rename(
            columns={
                MEASUREMENTS: r"$|\symMeasurements{}{}{}|$",
                # The macro already includes the surrounding |
                NUM_SIGNIFICANT: r"\symNumSig{}",
            }
        )
        # Center all headers over their columns
        df.columns = [rf"\multicolumn{{1}}{{c}}{{{c}}}" for c in df.columns]

        table = dataframe_to_table(
            df,
            table_format,
            hrules=True,
            column_format="ll" + "r" * len(counts),
            label="tab:hc_effect_sizes",
            caption=r"Effect sizes of the significant performance changes. For"
            r" each subject system, we report the total number of measurements"
            r" ($|\symMeasurements{}{}{}|$), the total number of significant"
            r" findings (\symNumSig{}), and how many of them fall into each"
            r" effect size category.",
        )
        if show_total:
            table = add_latex_total_rule(table)
        if wrap_table:
            # Wrap only after inserting the rule
            table = wrap_table_in_latex_document(table)
        return table

    @staticmethod
    def _to_html(
        df: pd.DataFrame,
        table_format: TableFormat,
        show_total: bool,
        wrap_table: bool,
    ) -> str:
        df.index = [get_project_display_name(p) for p in df.index]
        first_effect_size = next(iter(EFFECT_SIZE_COLUMNS.values()))
        styles = html_table_styles(
            [df.columns.get_loc(c) for c in (MEASUREMENTS, first_effect_size)],
            total_row=len(df.index) - 1 if show_total else None,
        )
        style = (
            df.style.set_uuid("hc_effect_sizes")
            .set_table_styles(styles)
            .set_caption(_HTML_CAPTION)
        )
        return dataframe_to_table(
            df, table_format, style=style, doctype_html=wrap_table
        )

    def tabulate(self, table_format: TableFormat, wrap_table: bool) -> str:
        """Tabulates the HC effect sizes table."""
        df = sort_df_by_project_domains(self._compute_counts(), "project")
        df = df.set_index("project")

        show_total = self.table_kwargs.get("show_total", False)
        if show_total:
            df.loc[TOTAL_LABEL] = df.sum()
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

        df.index = df.index.map(get_project_display_name)
        df.index.name = "Project"
        return dataframe_to_table(df, table_format, wrap_table=wrap_table)


class HCEffectSizesTableGenerator(
    TableGenerator,
    generator_name="hc_effect_sizes",
    options=[
        make_cli_option(
            "--show-total",
            is_flag=True,
            default=False,
            help="Add a total row summing up all subject systems.",
        ),
    ],
):
    """Generator for the HC effect sizes table."""

    def generate(self) -> list[Table]:
        """Generates the HC effect sizes table."""
        return [HCEffectSizesTable(self.table_config, **self.table_kwargs)]
