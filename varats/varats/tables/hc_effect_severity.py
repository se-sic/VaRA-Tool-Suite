"""Table classifying significant performance impacts by their severity."""

import re
import typing as tp
from itertools import groupby

import click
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
    TOTAL_LABEL,
    add_latex_total_rule,
    format_html_count_with_share,
    format_latex_percent,
    get_project_display_name,
    get_project_domain,
    html_table_styles,
    reformat_project_column,
    sort_df_by_project_domains,
)
from varats.ts_utils.cli_util import make_cli_option

NUM_SIGNIFICANT = "Significant Effects"

DEFAULT_BUCKETS = "5,10,20,50,100"

BOTH_DIRECTIONS = "±"

# Headers of the column groups for each direction
DIRECTION_HEADERS = {
    BOTH_DIRECTIONS: "Absolute relative change",
    "-": "Regressions",
    "+": "Improvements",
}

# Prefixes of the bucket labels in tables with a single header row
DIRECTION_PREFIXES = {BOTH_DIRECTIONS: "", "-": "Regr. ", "+": "Impr. "}


class SeverityBucket(tp.NamedTuple):
    """
    Range of relative changes, given by their direction and magnitude.

    A bucket contains all changes in its direction whose magnitude (in percent)
    is greater than ``lower`` and at most ``upper``. Buckets without an upper
    bound contain all changes beyond ``lower``.
    """

    direction: str
    lower: int
    upper: int | None

    @property
    def range_label(self) -> str:
        """Range of magnitudes, e.g., ``≤5%``, ``5–10%``, or ``>10%``."""  # noqa: RUF002
        if self.upper is None:
            return f">{self.lower}%"
        if self.lower == 0:
            return f"≤{self.upper}%"
        return f"{self.lower}\u2013{self.upper}%"

    @property
    def latex_range_label(self) -> str:
        """Range of magnitudes for LaTeX tables."""
        if self.upper is None:
            return rf"$>{self.lower}\,\%$"
        if self.lower == 0:
            return rf"$\leq{self.upper}\,\%$"
        return rf"{self.lower}--{self.upper}\,\%"

    @property
    def label(self) -> str:
        """Unique label including the direction, e.g., ``Regr. ≤5%``."""
        return DIRECTION_PREFIXES[self.direction] + self.range_label

    def count(self, changes: pd.Series) -> int:
        """Count the relative changes (as fractions) within this bucket."""
        if self.direction == "+":
            magnitudes = changes[changes >= 0]
        elif self.direction == "-":
            magnitudes = -changes[changes < 0]
        else:
            magnitudes = changes.abs()

        # The first bucket of a direction also contains changes of exactly 0
        in_bucket = (magnitudes > self.lower / 100) | (
            (self.lower == 0) & (magnitudes == 0)
        )
        if self.upper is not None:
            in_bucket &= magnitudes <= self.upper / 100
        return int(in_bucket.sum())


def parse_severity_buckets(spec: str) -> list[SeverityBucket]:
    """
    Parse a comma-separated list of bucket bounds (in percent).

    Either all or none of the bounds must have a sign:
    - ``5,10``: each bound creates one bucket for both directions
    - ``+5,-5,+20``: each bound creates a bucket for the given direction only

    Each bucket starts where the next smaller one of the same direction ends, so
    buckets never overlap. Buckets for all changes beyond the largest bound of
    each direction are added automatically, so that the buckets always cover all
    changes.

    Returns:
        the buckets; buckets for both directions are ordered by magnitude,
        directed buckets from the most negative to the most positive one

    Raises:
        ValueError: if the specification is invalid
    """
    bounds: dict[str, list[int]] = {}
    for item in spec.split(","):
        match = re.fullmatch(r"([+-]?)(\d+)", item.strip(), re.ASCII)
        if not match or int(match[2]) == 0:
            raise ValueError(
                f"'{item.strip()}' is not a non-zero integer with optional sign"
            )
        direction = match[1] or BOTH_DIRECTIONS
        bound = int(match[2])
        if bound in bounds.setdefault(direction, []):
            raise ValueError(f"duplicate bucket '{item.strip()}'")
        bounds[direction].append(bound)

    if BOTH_DIRECTIONS in bounds and len(bounds) > 1:
        raise ValueError(
            "buckets with and without sign overlap and cannot be mixed"
        )

    def create_buckets(direction: str) -> list[SeverityBucket]:
        edges = [0, *sorted(bounds.get(direction, []))]
        return [
            SeverityBucket(direction, lower, upper)
            for lower, upper in zip(edges, [*edges[1:], None])
        ]

    if BOTH_DIRECTIONS in bounds:
        return create_buckets(BOTH_DIRECTIONS)
    return [*reversed(create_buckets("-")), *create_buckets("+")]


def _validate_buckets(
    ctx: click.Context,  # noqa: ARG001
    param: click.Parameter,  # noqa: ARG001
    value: str,
) -> str:
    """Validate the buckets but keep the string, as artefacts store it."""
    try:
        parse_severity_buckets(value)
    except ValueError as err:
        raise click.BadParameter(str(err)) from err
    return value


def _group_by_direction(
    buckets: list[SeverityBucket],
) -> list[tuple[str, list[SeverityBucket]]]:
    """Group the (ordered) buckets by the header of their direction."""
    return [
        (DIRECTION_HEADERS[direction], list(group))
        for direction, group in groupby(buckets, key=lambda b: b.direction)
    ]


def _add_latex_group_header(
    table: str, buckets: list[SeverityBucket], bucket_span: int
) -> str:
    """Insert a header row naming the directions above the bucket headers."""
    # The buckets are preceded by project, domain, and significant effects
    start = 4
    header = " & &"
    rules = ""
    for name, group in _group_by_direction(buckets):
        span = len(group) * bucket_span
        header += rf" & \multicolumn{{{span}}}{{c}}{{{name}}}"
        rules += rf"\cmidrule(lr){{{start}-{start + span - 1}}}"
        start += span
    return table.replace(
        "\\toprule\n", f"\\toprule\n{header} \\\\\n{rules}\n", 1
    )


def _compute_shares(
    counts: pd.DataFrame, buckets: list[SeverityBucket]
) -> pd.DataFrame:
    """
    Compute the share of each bucket relative to all significant effects.

    Returns:
        dataframe with the same index as ``counts`` and one column per bucket;
        shares are nan if there are no significant effects
    """
    total = counts[NUM_SIGNIFICANT]
    return counts[[b.label for b in buckets]].div(
        total.where(total > 0), axis="index"
    )


class HCEffectSeverityTable(Table, table_name="hc_effect_severity"):
    """
    Significant performance impacts by severity and subject system.

    The severity of an impact is its mean relative change compared to the
    baseline. Positive changes are improvements, independent of whether higher
    or lower values of the metric are better.

    For each subject system, we report:
    - The domain of the subject system
    - The number of significant effects
    - The number of significant effects per severity bucket

    The buckets can be configured with ``--buckets``, see
    ``parse_severity_buckets``. With ``--show-total``, a total row summing up
    all subject systems is added. With ``--show-shares``, the number of effects
    in each bucket is accompanied by its share relative to the number of
    significant effects of the subject system.
    """

    @staticmethod
    def _compute_counts(buckets: list[SeverityBucket]) -> pd.DataFrame:
        data = filter_baseline_rows(get_all_data())

        rows = []
        for project, project_data in data.groupby("project"):
            changes = filter_for_significant_changes(project_data)[
                "value_relative"
            ].apply(np.mean)
            row = {"project": project, NUM_SIGNIFICANT: len(changes)}
            row.update({b.label: b.count(changes) for b in buckets})
            rows.append(row)

        return pd.DataFrame(rows)

    @staticmethod
    def _to_latex(
        df: pd.DataFrame,
        shares: pd.DataFrame | None,
        buckets: list[SeverityBucket],
        table_format: TableFormat,
        show_total: bool,
        wrap_table: bool,
    ) -> str:
        # Half spaces as thousands separators
        counts = df.columns.drop("Domain")
        df[counts] = df[counts].map(lambda x: f"{x:,}".replace(",", r"\,"))

        bucket_format = "r"
        bucket_span = 1
        shares_caption = ""
        if shares is not None:
            # Let each bucket span two columns, separated by a normal space, so
            # that both counts and shares are aligned
            bucket_format = r"r@{\ }r"
            bucket_span = 2
            for col in shares.columns:
                df[col] += shares[col].map(
                    lambda share: (
                        " & "
                        if pd.isna(share)
                        else f" & ({format_latex_percent(share, '.1f')})"
                    )
                )
            shares_caption = (
                r" Shares in parentheses are relative to the number of"
                r" significant findings of the respective subject system."
            )

        df = reformat_project_column(df)
        df.index.name = None
        # Center all headers over their columns. The macro for the significant
        # findings already includes the surrounding |
        df.columns = [
            r"\multicolumn{1}{c}{Domain}",
            r"\multicolumn{1}{c}{\symNumSig{}}",
            *(
                rf"\multicolumn{{{bucket_span}}}{{c}}{{{b.latex_range_label}}}"
                for b in buckets
            ),
        ]

        table = dataframe_to_table(
            df,
            table_format,
            hrules=True,
            column_format="llr" + bucket_format * len(buckets),
            label="tab:hc_effect_severity",
            caption=r"Severity of the significant performance changes. For"
            r" each subject system, we report the total number of significant"
            r" findings (\symNumSig{}), and how many of them fall into each"
            r" severity bucket, based on the mean relative change compared to"
            r" the baseline. Upper bounds of the buckets are inclusive."
            + shares_caption,
        )
        table = _add_latex_group_header(table, buckets, bucket_span)
        if show_total:
            table = add_latex_total_rule(table)
        if wrap_table:
            # Wrap only after inserting the rule. With shares, the table is too
            # wide for portrait mode.
            table = wrap_table_in_latex_document(
                table, landscape=shares is not None
            )
        return table

    @staticmethod
    def _to_html(
        df: pd.DataFrame,
        shares: pd.DataFrame | None,
        buckets: list[SeverityBucket],
        table_format: TableFormat,
        show_total: bool,
        wrap_table: bool,
    ) -> str:
        shares_caption = ""
        if shares is not None:
            for col in shares.columns:
                df[col] = [
                    format_html_count_with_share(count, share)
                    for count, share in zip(df[col], shares[col])
                ]
            shares_caption = (
                " Shares in parentheses are relative to the number of "
                "significant effects of the respective subject system."
            )

        df.index = [get_project_display_name(p) for p in df.index]
        groups = _group_by_direction(buckets)
        # The first levels must differ, as pandas would merge them otherwise
        df.columns = pd.MultiIndex.from_tuples(
            [
                ("", "Domain"),
                (" ", NUM_SIGNIFICANT),
                *(
                    (name, b.range_label)
                    for name, group in groups
                    for b in group
                ),
            ]
        )
        styles = html_table_styles(
            [
                1,
                *(
                    df.columns.get_loc((name, group[0].range_label))
                    for name, group in groups
                ),
            ],
            total_row=len(df.index) - 1 if show_total else None,
        )
        # Escape the > of the open-ended buckets
        style = (
            df.style.format_index(escape="html", axis="columns")
            .set_uuid("hc_effect_severity")
            .set_table_styles(styles)
            .set_caption(
                "<b>Severity of the significant performance changes per "
                "subject system.</b> "
                f"{NUM_SIGNIFICANT}: number of significant effects; "
                "remaining columns: number of significant effects in the "
                "respective severity bucket, based on the mean relative change "
                "compared to the baseline. Upper bounds of the buckets are "
                "inclusive." + shares_caption
            )
        )
        return dataframe_to_table(
            df, table_format, style=style, doctype_html=wrap_table
        )

    def tabulate(self, table_format: TableFormat, wrap_table: bool) -> str:
        """Tabulates the HC effect severity table."""
        buckets = parse_severity_buckets(
            self.table_kwargs.get("buckets", DEFAULT_BUCKETS)
        )
        df = sort_df_by_project_domains(
            self._compute_counts(buckets), "project"
        ).set_index("project")

        show_total = self.table_kwargs.get("show_total", False)
        if show_total:
            df.loc[TOTAL_LABEL] = df.sum()
        shares = (
            _compute_shares(df, buckets)
            if self.table_kwargs.get("show_shares", False)
            else None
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
            return self._to_latex(
                df, shares, buckets, table_format, show_total, wrap_table
            )
        if table_format.is_html():
            return self._to_html(
                df, shares, buckets, table_format, show_total, wrap_table
            )

        if shares is not None:
            for col in shares.columns:
                df.insert(
                    df.columns.get_loc(col) + 1,
                    f"Share {col}",
                    (shares[col] * 100).round(1),
                )

        df.index = df.index.map(get_project_display_name)
        df.index.name = "Project"
        return dataframe_to_table(df, table_format, wrap_table=wrap_table)


class HCEffectSeverityTableGenerator(
    TableGenerator,
    generator_name="hc_effect_severity",
    options=[
        make_cli_option(
            "--buckets",
            type=str,
            default=DEFAULT_BUCKETS,
            show_default=True,
            metavar="BOUNDS",
            callback=_validate_buckets,
            help="Comma-separated bounds of the severity buckets in percent. "
            "Bounds without sign (e.g., 5,10,25) create one bucket for both "
            "directions, bounds with sign (e.g., +5,-5,+20,+30) only for the "
            "given direction. Changes beyond the largest bounds are reported "
            "in additional buckets.",
        ),
        make_cli_option(
            "--show-total",
            is_flag=True,
            default=False,
            help="Add a total row summing up all subject systems.",
        ),
        make_cli_option(
            "--show-shares",
            is_flag=True,
            default=False,
            help="Show the share relative to the number of significant effects "
            "next to the number of effects in each bucket.",
        ),
    ],
):
    """Generator for the HC effect severity table."""

    def generate(self) -> list[Table]:
        """Generates the HC effect severity table."""
        return [HCEffectSeverityTable(self.table_config, **self.table_kwargs)]
