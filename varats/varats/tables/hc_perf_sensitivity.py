"""Table summarizing the performance sensitivity to settings/alternatives."""

import pandas as pd

from varats.data.databases.hidden_configurability_database import (
    aggregate_data_for_cs,
    calculate_kruskal_wallis_summary,
)
from varats.experiments.vara.hidden_configurability_experiments import (
    _PROJECT_WORKLOADS,
)
from varats.paper.paper_config import get_loaded_paper_config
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
    get_project_domain,
    reformat_project_column,
    sort_df_by_project_domains,
)
from varats.ts_utils.cli_util import make_cli_option

# Column groups of the LaTeX table: (research question, prefix of the range
# columns, suffix of the significance columns)
_RQ_GROUPS = [
    ("2.1", "setting", "settings"),
    ("2.2", "config_alt", "config_alts"),
]


def _latex_header() -> str:
    """
    Build the two-row LaTeX header of the table.

    The research questions are on top (with a rule below each), and below them
    the significance and range columns of each question.

    Each group consists of 5 table columns: absolute number and relative share
    of significant cases, and min, separator, and max of the range. The groups
    are preceded by the project and domain columns.
    """
    rq_cells, rules, sub_cells = [], [], []
    first_col = 3
    for rq, _, _ in _RQ_GROUPS:
        rq_cells.append(rf"\multicolumn{{5}}{{c}}{{\RQref{{{rq}}}}}")
        rules.append(rf"\cmidrule(lr){{{first_col}-{first_col + 4}}}")
        sub_cells.append(
            rf"\multicolumn{{2}}{{c}}{{$\symSig^{{{rq}}}_{{\symProject}}$}}"
        )
        sub_cells.append(
            rf"\multicolumn{{3}}{{c}}"
            rf"{{$\symRange^{{{rq}}}_{{\symProject}}$ (\%pt)}}"
        )
        first_col += 5
    return (
        " & & "
        + " & ".join(rq_cells)
        + " \\\\\n"
        + " ".join(rules)
        + "\n"
        + " & Domain & "
        + " & ".join(sub_cells)
        + " \\\\\n"
    )


def _replace_latex_header(table: str) -> str:
    """Replace the header rendered by pandas with ``_latex_header()``."""
    head, toprule, rest = table.partition("\\toprule\n")
    _, midrule, body = rest.partition("\\midrule\n")
    assert toprule and midrule, "Could not locate the table header"
    return head + toprule + _latex_header() + midrule + body


class HCPerfSensitivityTable(Table, table_name="hc_perf_sensitivity"):
    """
    Table to display sensitivity results.

    Shows the performance sensitivity of the hidden configurability subjects to
    changes in the configuration. The table includes the following columns:
    - Subject: The name of the subject system.
    - Domain: The domain of the subject system.
    - For RQ 2.1 (settings) and RQ 2.2 (alternatives), each:
      - #Sig: The number of significant settings/alternatives where the
        Kruskal-Wallis test showed significant differences in performance,
        and their relative share of all settings/alternatives.
      - Range (pp): The minimum and maximum performance range observed
        across all significant settings/alternatives.

    With ``--show-total``, a total row summing up all subject systems is added.
    """

    @staticmethod
    def _total_row(df: pd.DataFrame) -> dict:
        """Sum up all subject systems; the ranges span all of them."""
        row: dict = {"project": TOTAL_LABEL}
        for _, prefix, noun in _RQ_GROUPS:
            for col in (
                f"num_{noun}",
                f"num_sig_{noun}",
                f"num_{noun}_total",
            ):
                row[col] = int(df[col].sum())
            row[f"min_{prefix}_range"] = df[f"min_{prefix}_range"].min()
            row[f"max_{prefix}_range"] = df[f"max_{prefix}_range"].max()
        return row

    def _style_for_latex(self, df):
        kwargs: dict = {
            "hrules": True,
            "label": "tab:results_rq2",
            "caption": r"Summary of results for \RQref{2}. For each subject "
            r"system, we report the number of instances where we "
            r"found significant differences across alternatives "
            r"($\symSig^{2.1}_{\symProject}$) within a setting for"
            r" \RQref{2.1} and across settings "
            r"($\symSig^{2.2}_{\symProject}$) within an alternative "
            r"for \RQref{2.2}. In addition, we report the relative "
            r"share with respect to all settings and all alternatives."
            r" We also report the performance range in percentage "
            r"points observed across all significant settings "
            r"($\symRange^{2.1}_{\symProject}$) and alternatives "
            r"($\symRange^{2.2}_{\symProject}$)",
        }

        # Format the range columns such that:
        # - They are multiplied by 100 with 2 decimal places
        # - iff the value is < 1, simply show "<1" (in math mode).
        # Min and max are separate columns, separated by a column with a dash,
        # so that the values and dashes are aligned. Iff there is no range
        # (i.e., the values are nan), only the separator column shows "---".
        def format_range_value(x: float) -> str:
            return f"{x * 100:.2f}" if x >= 0.01 else r"$<1$"

        for _, prefix, _ in _RQ_GROUPS:
            min_col, max_col = f"min_{prefix}_range", f"max_{prefix}_range"
            has_range = df[min_col].notna() & df[max_col].notna()
            df[f"sep_{prefix}_range"] = has_range.map(
                {True: "--", False: "---"}
            )
            for col in (min_col, max_col):
                df[col] = df[col].apply(
                    lambda x: format_range_value(x) if pd.notna(x) else ""
                )
                df.loc[~has_range, col] = ""

        # Add the relative share with respect to all settings and alternatives
        # in parentheses as a separate column next to the sig columns
        for _, _, noun in _RQ_GROUPS:
            has_cases = df[f"num_{noun}"] > 0
            df[f"share_sig_{noun}"] = [
                f"({format_latex_percent(num / total)})" if valid else ""
                for num, total, valid in zip(
                    df[f"num_sig_{noun}"], df[f"num_{noun}_total"], has_cases
                )
            ]
            df[f"num_sig_{noun}"] = [
                str(num) if valid else "---"
                for num, valid in zip(df[f"num_sig_{noun}"], has_cases)
            ]

        # Debug print to show projects and number of settings/alternatives
        print(
            f"{df[['project', 'num_settings_total', 'num_config_alts_total']]}"
        )

        # Add the domain of each project (as in the project overview table)
        df["domain"] = df["project"].apply(
            lambda p: "" if p == TOTAL_LABEL else get_project_domain(p)
        )

        columns = ["project", "domain"]
        for _, prefix, noun in _RQ_GROUPS:
            columns += [
                f"num_sig_{noun}",
                f"share_sig_{noun}",
                f"min_{prefix}_range",
                f"sep_{prefix}_range",
                f"max_{prefix}_range",
            ]
        df = df[columns]

        # Column formats: The absolute number (left-aligned) and the relative
        # share (right-aligned) as well as min, dash, and max of the range are
        # separated by a normal space.
        kwargs["column_format"] = "ll" + r"l@{\ }rr@{\ }c@{\ }r" * len(
            _RQ_GROUPS
        )

        # Rows are already sorted by domain in tabulate()
        df = reformat_project_column(df)

        # The column names are replaced by _latex_header() after rendering
        df = df.set_index("project")
        df.index.name = None

        return df, kwargs

    def tabulate(self, table_format: TableFormat, wrap_table: bool) -> str:
        """Tabulate the performance sensitivity table."""
        case_studies = get_loaded_paper_config().get_all_case_studies()

        full_data = pd.DataFrame()

        for cs in case_studies:
            if cs.project_name not in _PROJECT_WORKLOADS:
                print(
                    f"Skipping {cs.project_name} as it is not "
                    f"an active HV subject system"
                )
                continue
            print(f"Processing {cs.project_name}...")

            cs_data = aggregate_data_for_cs(cs, None)
            cs_data["project"] = cs.project_name
            full_data = pd.concat([full_data, cs_data], ignore_index=True)

        kruskal_results = calculate_kruskal_wallis_summary(full_data)
        kruskal_results = sort_df_by_project_domains(kruskal_results, "project")

        show_total = self.table_kwargs.get("show_total", False)
        if show_total:
            total_row = pd.DataFrame([self._total_row(kruskal_results)])
            kruskal_results = pd.concat(
                [kruskal_results, total_row], ignore_index=True
            )

        if table_format == TableFormat.LATEX:
            kruskal_results, kwargs = self._style_for_latex(kruskal_results)
            table = _replace_latex_header(
                dataframe_to_table(kruskal_results, table_format, **kwargs)
            )
            if show_total:
                table = add_latex_total_rule(table)
            if wrap_table:
                # Wrap only after replacing the header
                table = wrap_table_in_latex_document(table)
            return table

        return dataframe_to_table(
            kruskal_results, table_format, wrap_table=wrap_table
        )


class HCPerfSensitivityTableGenerator(
    TableGenerator,
    generator_name="hc_perf_sensitivity",
    options=[
        make_cli_option(
            "--show-total",
            is_flag=True,
            default=False,
            help="Add a total row summing up all subject systems.",
        ),
    ],
):
    """Generator for the HCPerfSensitivityTable."""

    def generate(self) -> list[Table]:
        """Generate the performance sensitivity table."""
        return [HCPerfSensitivityTable(self.table_config, **self.table_kwargs)]
