"""Formatting helpers shared by the hidden configurability tables."""

import typing as tp

import pandas as pd

from varats.project.project_util import get_project_cls_by_name

CS_MAPPINGS = {
    "duckdb": r"\duckdb{}",
    "libzmq": r"\zmq{}",
    "7zip": r"\SZip{}",
    "FastDownward": r"\fd{}",
    "cadical": r"\cadical{}",
    "cryptominisat": r"\cms{}",
    "lrzip": r"\lrzip{}",
    "bzip2": r"\bzip{}",
    "brotli": r"\brotli{}",
    "xz": r"\xz{}",
    "libvpx": r"\vpx{}",
    "mariadb": r"\mariadb{}",
    "postgres": r"\psql{}",
    "x264": r"\xVid{}",
    "DunePerfRegression": r"\dune{}",
}

# Plain display names of the projects (as rendered by the macros in the paper)
# for non-LaTeX output, e.g., HTML tables of the supplement
CS_DISPLAY_NAMES = {
    "duckdb": "DuckDB",
    "libzmq": "LibZMQ",
    "7zip": "7-Zip",
    "FastDownward": "FastDownward",
    "cadical": "CaDiCaL",
    "cryptominisat": "CryptoMiniSAT",
    "lrzip": "lrzip",
    "bzip2": "bzip2",
    "brotli": "Brotli",
    "xz": "xz",
    "libvpx": "LibVPX",
    "mariadb": "MariaDB",
    "postgres": "PostgreSQL",
    "x264": "x264",
    "DunePerfRegression": "Dune",
}


# Label of the (optional) total row of the tables
TOTAL_LABEL = "Total"


def add_latex_total_rule(table: str) -> str:
    """Insert a rule above the total row of a rendered LaTeX table."""
    return table.replace(
        f"\n{TOTAL_LABEL} &", f"\n\\midrule\n{TOTAL_LABEL} &", 1
    )


_HTML_TABLE_CSS = (
    "border-collapse: collapse; "
    "font-family: -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; "
    "font-size: 0.9rem; margin: 1em 0;"
)
_HTML_CAPTION_CSS = (
    "caption-side: top; text-align: left; max-width: 52em; "
    "padding-bottom: 0.75em; line-height: 1.4;"
)


def html_table_styles(
    group_starts: tp.Iterable[int], total_row: int | None = None
) -> list[dict[str, tp.Any]]:
    """
    Styles for HTML tables with project names as index.

    The first column is expected to contain text (the domain of the projects),
    all others numbers.

    Args:
        group_starts: positions of the columns preceded by a vertical separator
        total_row: position of the total row, if there is one
    """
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
            "props": "text-align: right; font-variant-numeric: tabular-nums;",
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
    styles.extend(
        {"selector": f".col{col}", "props": "border-left: 1px solid #999;"}
        for col in group_starts
    )
    if total_row is not None:
        styles.append(
            {
                "selector": f"th.row{total_row}, td.row{total_row}",
                "props": "font-weight: bold; border-top: 1px solid #333;",
            }
        )
    return styles


def format_html_count_with_share(count: int, share: float) -> str:
    """Format a count and its share such that both align across rows."""
    if pd.isna(share):
        return str(count)
    percentage = f"({share * 100:.1f}%)"
    # Pad with figure spaces, which are as wide as a (tabular) digit
    padding = "\u2007" * (len("(100.0%)") - len(percentage))
    return f"{count} {padding}{percentage}"


def get_project_display_name(project_name: str) -> str:
    """Returns the plain display name of a project for non-LaTeX output."""
    return CS_DISPLAY_NAMES.get(project_name, project_name)


# Shorthands for domains whose names are too long for the tables
_DOMAIN_SHORTHANDS = {
    "High Performance Application": "HPC",
    "High Performance Applications": "HPC",
}


def get_project_domain(project_name: str) -> str:
    """Returns the (possibly shortened) domain name of a project."""
    domain = get_project_cls_by_name(project_name).DOMAIN
    name = str(getattr(domain, "value", domain))
    return _DOMAIN_SHORTHANDS.get(name, name)


def format_latex_percent(value: float, number_format: str = ".2f") -> str:
    r"""
    Format a ratio as a LaTeX percentage in math mode.

    The value is multiplied by 100 and followed by a half space and a percent
    sign, e.g., ``0.5833`` becomes ``$58.33\\,\\%$``.

    Args:
        value: the ratio to format (1.0 corresponds to 100 %)
        number_format: format spec for the number, e.g., ``"+.1f"``
    """
    return f"${value * 100:{number_format}}\\,\\%$"


def reformat_project_column(
    df: pd.DataFrame, column_name: str = "project"
) -> pd.DataFrame:
    """
    Replace project names with their LaTeX macros.

    Reformats the column ``column_name`` or, if no such column exists, the
    index with the same name.
    """
    # Check if the column exists in the DataFrame
    if column_name in df.columns:
        df[column_name] = df[column_name].apply(lambda x: CS_MAPPINGS.get(x, x))
    # Otherwise, check if the index name matches the column name and reformat
    # the index
    elif df.index.name == column_name:
        df.index = df.index.to_series().apply(lambda x: CS_MAPPINGS.get(x, x))
    return df


def sort_df_by_project_domains(
    df: pd.DataFrame, project_col: str, domain_col: str | None = None
) -> pd.DataFrame:
    """
    Sorts a given dataframe by the domains, and within by project name.

    If domain_col is None, the domain of each project is looked up from the
    domain registered in VaRA-TS for the corresponding project. The returned
    dataframe has the same columns (and index labels) as the input, only the
    row order changes.
    """

    def _domain_name(domain: tp.Any) -> str:
        # Domains may be ProjectDomains enum members or plain strings
        return str(getattr(domain, "value", domain))

    if domain_col is None:
        domain_by_project = {}
        for project in df[project_col].unique():
            # Load project by name
            project_cls = get_project_cls_by_name(project)
            domain_by_project[project] = _domain_name(project_cls.DOMAIN)
        domains = df[project_col].map(domain_by_project)
    else:
        domains = df[domain_col].map(_domain_name)

    # Compute the sort order on a separate key frame, so that no columns are
    # added to (or left behind in) the returned dataframe.
    sort_keys = pd.DataFrame(
        {
            "domain": domains.to_numpy(),
            "project": df[project_col].astype(str).str.lower().to_numpy(),
        }
    )
    order = sort_keys.sort_values(["domain", "project"], kind="stable").index
    return df.iloc[order]
