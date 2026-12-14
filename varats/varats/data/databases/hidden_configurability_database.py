"""Module for processing Hidden Configurability data."""

import ast
import math
import typing as tp
from collections import defaultdict
from enum import Enum
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import kruskal, mannwhitneyu, ttest_ind

from varats.base.configuration import PatchVariationConfiguration
from varats.data.cache_helper import cache_dataframe, load_cached_df_or_none
from varats.data.reports.hidden_configurability_report import MPRTimeWLAggregate
from varats.data.reports.testsuite_report import MPTestReport
from varats.experiments.base.run_workloads import RunPatchedWorkloads
from varats.experiments.hidden_config.benchbase_experiments import (
    BenchbaseHiddenConfig,
    MPBenchbaseReport,
)
from varats.experiments.hidden_config.hidden_config_utils import (
    get_all_variations_as_dict,
)
from varats.experiments.vara.hidden_configurability_experiments import (
    _PROJECT_WORKLOADS,
    TestPatchVariations,
    TimePatchedWorkloads,
    variation_value_to_str,
)
from varats.paper.case_study import CaseStudy
from varats.paper.paper_config import get_loaded_paper_config, get_paper_config
from varats.paper_mgmt.case_study import get_case_study_file_name_filter
from varats.project.varats_project import VProject
from varats.projects.cpp_projects.duckdb import (
    DuckDBBenchmarkAggregate,
    DuckDBMPReport,
)
from varats.projects.cpp_projects.libzmq import (
    LibZMQMPReport,
    LibZMQWLAggregate,
)
from varats.revision.revisions import get_processed_revisions_files
from varats.utils.config import load_configuration_map_for_case_study
from varats.utils.testsuite_utils import TestResult

if tp.TYPE_CHECKING:
    from varats.report.gnu_time_report import WLTimeReportAggregate

CACHE_DATA_ID = "hc_database"

ACTIVE_HV_PROJECTS = [
    "lrzip",
    "7zip",
    "brotli",
    "bzip2",
    "xz",
    "libzmq",
    "FastDownward",
    # "libvpx",
    "mariadb",
    "postgresql",
    "cryptominisat",
    "cadical",
]


def get_num_patch_variations(project: VProject) -> int:
    """Returns the number of patch variations for a given project."""
    paper_config = get_paper_config()
    case_study = paper_config.get_case_studies(project.NAME)[0]

    config_map = load_configuration_map_for_case_study(
        paper_config, case_study, PatchVariationConfiguration
    )

    config_ids = config_map.ids()

    return len(config_ids)


def get_num_config_opportunities(project: type[VProject]) -> int:
    """
    Returns the number of configuration opportunities of a project.

    The patches defined in the project's patch variation configuration map are
    the source of truth for the configuration opportunities: The map holds one
    entry per opportunity plus one empty entry for the unmodified program.
    Projects without defined patches have no opportunities.
    """
    try:
        return max(get_num_patch_variations(project) - 1, 0)
    except FileNotFoundError:
        # No case study file with a configuration map for this project
        return 0


def extract_config_point(full_name: str) -> tuple[str, str]:
    """
    Extract the configuration point and its value from a patch name.

    Patch names follow the pattern:
    "patched_<len>_<config_point>=<value>_<base-name>.zip"
    where <len> is the length of the <config_point>=<value>.
    We want to extract <config_point> and <value>.
    Example: "patched_15_opt_level=3_basefile.c.zip" -> ("opt_level", "3")
    """
    name_path = Path(full_name).name.removesuffix(".zip")
    name_path = name_path[len("patched_") :]
    split_leftover_fn = name_path.partition("_")
    shortname_length = int(split_leftover_fn[0])
    config_part = "".join(split_leftover_fn[2:])[:shortname_length]
    config_point = config_part.split('=')
    return config_point[0], config_point[1]


def get_configuration_points(report_file: MPRTimeWLAggregate) -> list[str]:
    """Get the unique configuration points from a report file."""
    return list(
        {
            extract_config_point(patch_name)[0]
            for patch_name in report_file.get_patch_names()
        }
    )


def filter_for_significant_changes(df: pd.DataFrame) -> pd.DataFrame:
    """
    Filter rows to relevant ones for evaluation.

    The rows are relevant iff:
    - The change is statistically significant (p-value < 0.05)
    - The change has at least a small effect size (Cohen's d >= 0.2)
    """
    return df[
        (df["significance"].apply(lambda x: x.pvalue < 0.05))
        & (df["effect_size"].apply(lambda x: abs(x) >= EffectSize.SMALL))
    ]


def add_significance_groups(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add a column "significant_change" to the DataFrame.

    Could be used to calculate "inter-rater agreement"

    We add the following groups:
    - non_significant (change is not statistically significant)
    - significant_pos (change is statistically significant and
                       has a positive impact on mean performance)
    - significant_neg (change is statistically significant and
                       has a negative impact on mean performance)
    - error (Row has an error, e.g., missing values)
    """

    def calculate_significance(row):
        if isinstance(row["significance"], float) and math.isnan(
            row["significance"]
        ):
            return "error"
        if isinstance(row["effect_size"], float) and math.isnan(
            row["effect_size"]
        ):
            return "error"

        if not (
            row["significance"].pvalue < 0.05
            and abs(row["effect_size"]) >= EffectSize.SMALL
        ):
            return "non_significant"

        if np.mean(row["value_relative"]) > 0:
            return "significant_pos"

        return "significant_neg"

    df["significant_change"] = df.apply(calculate_significance, axis=1)
    return df


def filter_baseline_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Filter rows to only include baseline rows."""
    return df[df["config_opportunity"] != "__baseline__"]


def get_data_for_single_config(
    cs: CaseStudy, config_id: int | None = None
) -> pd.DataFrame:
    """Get data for a single configuration ID."""
    result_df = _load_cached_df(cs.project_name, config_id)

    if result_df is None:
        # Case distinction for specific projects
        if cs.project_name == "libzmq":
            # TODO: Update for use with multiple binaries # noqa: FIX002
            df1 = _get_data_single_config_default(cs, config_id)
            # binary-wl names are "{bin}/{wl}" from this report,
            # but just "{wl}" from the libzmq-specific report,
            # so we need to adjust the binary-wl names in this
            df1["binary-wl"] = df1["binary-wl"].apply(
                lambda x: x.split("/")[-1]
            )

            df2 = _get_data_single_config_libzmq(cs, config_id)
            result_df = pd.concat([df1, df2], ignore_index=True)

        elif cs.project_name in ["mariadb", "postgres", "mysql"]:
            result_df = _get_data_single_config_benchbase(cs, config_id)
        elif cs.project_name == "duckdb":
            # Empty dataframe until implemented
            result_df = _get_data_single_config_duckdb(cs, config_id)
        else:
            result_df = _get_data_single_config_default(cs, config_id)

        # Enrich data with testsuite information
        if not result_df.empty:
            _cache_df(result_df, cs.project_name, config_id)

    if cs.project_name == "libzmq" and not result_df.empty:
        # The results contain measurements of workloads that are no longer
        # defined (e.g., "bench-inproc-thr" without a message size), which
        # would otherwise show up as additional settings.
        defined_wl = result_df["binary-wl"].isin(_PROJECT_WORKLOADS["libzmq"])
        if not defined_wl.all():
            print(
                f"Dropping {(~defined_wl).sum()} rows of undefined libzmq "
                f"workloads: "
                f"{sorted(result_df.loc[~defined_wl, 'binary-wl'].unique())}"
            )
            result_df = result_df[defined_wl]

    # Report all rows where the value column has at least 10 measurements,
    # We should look into these and repeat the measurements if possible
    false_rows = result_df[result_df["value"].apply(lambda x: len(x) < 10)]
    if not false_rows.empty:
        for _, row in false_rows.iterrows():
            print(
                f"Warning: {row['binary-wl']}, {row['config_opportunity']}, "
                f"{row['variation']}, metric {row['metric']} has less than 10 "
                f"measurements ({len(row['value'])} measurements)."
            )

    # Exclude all rows where the value column has less than 10 measurements.
    # This would be an error in our measurement setup that we should look into.
    return result_df[result_df["value"].apply(lambda x: len(x) >= 10)]


def group_kruskal_wallis(df: pd.DataFrame, group_by: list[str]) -> pd.DataFrame:
    """
    Group-wise kruskal-wallis H-test.

    Args:
        df: The input dataframe containing the data.
        group_by: A list of column names to group by.

    Returns:
        A new dataframe with the Kruskal-Wallis H-test results for each group.
    """

    # Group by binary-wl, metric, and config_id
    # then calculate the Kruskal-Wallis H-test
    def kruskal_wallis(group):
        # Get identifier of the current group from the first row of the group
        group_id = group.name

        if isinstance(group_id, tuple):
            group_id = "_".join([str(col) for col in group_by])

        if len(group) < 2:
            return pd.Series(
                {
                    "kruskal_statistic": np.nan,
                    "kruskal_pvalue": np.nan,
                    "effect_size": np.nan,
                    "mean_values_relative": [],
                    "id": group_id,
                }
            )

        # Extract the value_relative lists for each variation
        data = [row["value_relative"] for _, row in group.iterrows()]

        # Perform the Kruskal-Wallis H-test
        statistic, pvalue = kruskal(*data)

        # Calculate eta-squared as a measure of effect size
        # eta^2 = (H- k + 1) / (n - k), where H is the Kruskal-Wallis statistic,
        # k is the number of groups, and n is the total number of observations
        eta_squared = (statistic - len(data) + 1) / (
            sum(len(d) for d in data) - len(data)
        )

        return pd.Series(
            {
                "kruskal_statistic": statistic,
                "kruskal_pvalue": pvalue,
                "effect_size": eta_squared,
                "mean_values_relative": [np.mean(d) for d in data],
                "id": group_id,
            }
        )

    def means_min_max(group):
        if len(group) == 0:
            return pd.Series(
                {
                    "min_value_relative_mean": np.nan,
                    "max_value_relative_mean": np.nan,
                }
            )

        lists = [vr for vr in group["value_relative"] if vr is not None]
        if len(lists) == 0:
            return pd.Series(
                {
                    "min_value_relative_mean": np.nan,
                    "max_value_relative_mean": np.nan,
                }
            )

        means = [
            np.mean(values_rel) if len(values_rel) > 0 else np.nan
            for values_rel in lists
        ]
        return pd.Series(
            {
                "min_value_relative_mean": np.nanmin(means),
                "max_value_relative_mean": np.nanmax(means),
            }
        )

    summary = (
        df[df["config_opportunity"] != "__baseline__"]
        .groupby(group_by)
        .apply(kruskal_wallis)
    )
    minmax_summary = df.groupby(group_by).apply(means_min_max)

    return pd.concat([summary, minmax_summary], axis=1)


def filter_significant_kruskal_wallis(df: pd.DataFrame) -> pd.DataFrame:
    """
    Get significant Kruskal-Wallis H-test results for specified grouping.

    Args:
        df: The input dataframe containing the data.
        p_value: The significance level for the Kruskal-Wallis test.
        min_effect_size: The minimum effect size to consider a result
                         significant.

    Returns:
        A filtered dataframe containing only the significant Kruskal-Wallis
        H-test results.
    """
    return df[(df["kruskal_pvalue"] < 0.05) & (df["effect_size"] >= 0.06)]


def calculate_kruskal_wallis_summary(df: pd.DataFrame) -> pd.DataFrame:
    """
    Calculate Kruskal-Wallis H-test based on the value_relative column.

    Calculates for two dimensions:
        1. Fixing a setting (Combination of binary-wl, metric, and config_id)
          --> are there differences between the variations of this setting?
        2. Fixing a configuration alternative
        (Combination of config_opportunity and variation)
         --> are there differences between the different binary-wl, config_id
            and metric combinations for this configuration alternative?
    Receives as input the full dataframe including data for all projects.
    Returns a summary dataframe with the columns:
        - project:      Project name
        - num_settings: Number of settings with at least two variations that
                        are significantly different from the baseline
        - num_sig
    """
    result_df = df.copy().fillna(-1)

    # Filter out baseline rows
    filtered_df = filter_baseline_rows(result_df)

    # Get total number of settings and configuration alternatives for each
    # project
    base_data = pd.DataFrame.from_records(
        [
            {
                "project": p,
                "num_settings": filtered_df[filtered_df["project"] == p]
                .groupby(["binary-wl", "metric", "config_id"])
                .ngroups,
                "num_config_alts": filtered_df[filtered_df["project"] == p]
                .groupby(["config_opportunity", "variation"])
                .ngroups,
            }
            for p in df["project"].unique()
        ]
    )

    # Select only significant changes
    significant_df = filter_for_significant_changes(filtered_df)

    projects = df["project"].unique()

    data_rows = []

    for p in projects:
        print(f"Calculating Kruskal-Wallis H-test for project {p}...")
        project_df = significant_df[significant_df["project"] == p]

        if project_df.empty:
            print(
                f"No significant changes found for project {p}, "
                f"skipping Kruskal-Wallis H-test."
            )
            continue

        setting_summary = project_df.groupby(
            ["binary-wl", "metric", "config_id"]
        )

        num_settings = setting_summary.ngroups
        num_settings_total = base_data[base_data["project"] == p][
            "num_settings"
        ].array[0]
        setting_results = group_kruskal_wallis(
            project_df, group_by=["binary-wl", "metric", "config_id"]
        )
        setting_results["mean_diff"] = (
            setting_results["max_value_relative_mean"]
            - setting_results["min_value_relative_mean"]
        )

        sig_settings = filter_significant_kruskal_wallis(setting_results)

        num_sig_settings = sig_settings.shape[0]

        # Repeat for configuration alternatives
        config_alt_summary = project_df.groupby(
            ["config_opportunity", "variation"]
        )

        num_conf_alts = config_alt_summary.ngroups
        num_conf_alts_total = base_data[base_data["project"] == p][
            "num_config_alts"
        ].to_numpy()[0]

        config_alt_results = group_kruskal_wallis(
            project_df, ["config_opportunity", "variation"]
        )
        config_alt_results["mean_diff"] = (
            config_alt_results["max_value_relative_mean"]
            - config_alt_results["min_value_relative_mean"]
        )

        sig_alts = filter_significant_kruskal_wallis(config_alt_results)

        num_sig_config_alts = sig_alts.shape[0]

        data_rows.append(
            {
                "project": p,
                "num_settings": num_settings,
                "num_sig_settings": num_sig_settings,
                "min_setting_range": sig_settings["mean_diff"].min(),
                "max_setting_range": sig_settings["mean_diff"].max(),
                "num_config_alts": num_conf_alts,
                "num_sig_config_alts": num_sig_config_alts,
                "min_config_alt_range": sig_alts["mean_diff"].min(),
                "max_config_alt_range": sig_alts["mean_diff"].max(),
                "num_settings_total": num_settings_total,
                "num_config_alts_total": num_conf_alts_total,
            }
        )

    return pd.DataFrame.from_records(data_rows)


def _add_testsuite_info(df: pd.DataFrame, cs: CaseStudy) -> pd.DataFrame:
    result_files = get_processed_revisions_files(
        cs.project_name,
        TestPatchVariations,
        TestPatchVariations.report_spec().main_report,
        get_case_study_file_name_filter(cs),
        only_newest=False,
    )

    def _is_equivalent(base_results, patched_results) -> bool:
        for test_name, base_status in base_results.items():
            if test_name not in patched_results:
                # Not sure how that would happen, but ignore
                continue

            patched_status = patched_results[test_name]

            # We are mostly interested in cases where the base test passed,
            # but the patched test failed in some way
            if base_status == TestResult.PASSED and patched_status in {
                TestResult.FAILED,
                TestResult.TIMEOUT,
                TestResult.UNKNOWN,
            }:
                return False

        return True

    if len(result_files) != 1:
        print(
            f"More than one result for {cs.project_name}. Using the first one."
        )

    report: MPTestReport = MPTestReport(result_files[0].full_path())

    __test_to_ignore: dict[str, list[str]] = {
        "libzmq": ["(empty).test_hwm", "(empty).test_hwm_pubsub"],
        "brotli": [],
        "libvpx": [],
        "FastDownward": [],
        "DunePerfRegression": [],
    }

    def _cleanup(results: dict[str, TestResult]) -> dict[str, TestResult]:
        if cs.project_name in __test_to_ignore:
            for test_name in __test_to_ignore[cs.project_name]:
                if test_name in results:
                    results.pop(test_name)

        return results

    base_report = report.get_baseline_report()
    base_results = _cleanup(base_report.results)

    df["testsuite_equivalent"] = None

    for patch_name in report.get_patch_names():
        patched_report = report.get_report_for_patch(patch_name)
        patched_results = _cleanup(patched_report.results)

        opportunity, variation = extract_config_point(
            patched_report.filename.filename
        )

        # Add a column for the testsuite result
        df.loc[
            (df["config_opportunity"] == opportunity)
            & (df["variation"] == variation),
            "testsuite_equivalent",
        ] = _is_equivalent(base_results, patched_results)

    return df


def _get_data_single_config_libzmq(
    cs, config_id: int | None = None
) -> pd.DataFrame:
    # Load all result files from RunAllWorkloads experiment
    result_files = get_processed_revisions_files(
        "libzmq",
        RunPatchedWorkloads,
        RunPatchedWorkloads.report_spec().main_report,
        get_case_study_file_name_filter(cs),
        config_id=config_id,
        only_newest=False,
    )

    if len(result_files) == 0:
        print(f"No results found for {cs.project_name} ({config_id=})")
        return pd.DataFrame()

    data_rows = []
    base_values = {}

    def _extract_baselines_from_report(
        report: LibZMQWLAggregate,
        metric: str,
        config_id: int | None,
        base_values,
    ):
        result = [
            {
                "binary-wl": f"{wl}",
                "config_opportunity": "__baseline__",
                "variation": None,
                "metric": metric,
                "value": report.metrics[metric][wl],
                "config_id": config_id,
            }
            for wl in report.workload_names()
        ]

        base_values[metric] = {
            wl: np.mean(report.metrics[metric][wl])
            for wl in report.workload_names()
        }

        return result

    def _extract_patched_values_from_report(
        report: LibZMQWLAggregate,
        metric: str,
        config_id: int | None,
        config_opportunity: str,
        variation: str,
        base_values,
        negate_relative: bool = False,
    ):
        metric_values = {
            wl: report.metrics[metric][wl] for wl in report.workload_names()
        }

        return [
            {
                "binary-wl": f"{wl}",
                "config_opportunity": config_opportunity,
                "variation": variation,
                "metric": metric,
                "value": metric_values[wl],
                "value_relative": [
                    float((t / base_values[metric][wl]) - 1)
                    * (-1 if negate_relative else 1)
                    for t in metric_values[wl]
                ],
                "config_id": config_id,
            }
            for wl in report.workload_names()
        ]

    for result_file in result_files:
        # Load report as LibZMQMPReport
        report: LibZMQMPReport = LibZMQMPReport(result_file.full_path())

        for binary in report.binaries:
            base_report = report.baseline(binary)
            if "inproc_lat" in base_report.filename.filename:
                metric = "latency"
                new_rows = _extract_baselines_from_report(
                    base_report, metric, config_id, base_values
                )
                data_rows.extend(new_rows)

            elif "inproc_thr" in base_report.filename.filename:
                new_rows = _extract_baselines_from_report(
                    base_report, "throughput_mb", config_id, base_values
                )
                data_rows.extend(new_rows)

            elif "benchmark_radix_tree" in base_report.filename.filename:
                new_rows = _extract_baselines_from_report(
                    base_report, "trie_lookup_time", config_id, base_values
                )
                data_rows.extend(new_rows)

                new_rows = _extract_baselines_from_report(
                    base_report, "radix_tree_time", config_id, base_values
                )
                data_rows.extend(new_rows)

            for patch_name in report.get_patch_names():
                patched_report = report.patched(binary, patch_name)
                opportunity, variation = extract_config_point(
                    patched_report.filename.filename
                )

                if "inproc_lat" in patched_report.filename.filename:
                    data_rows.extend(
                        _extract_patched_values_from_report(
                            patched_report,
                            metric,
                            config_id,
                            opportunity,
                            variation,
                            base_values,
                            negate_relative=True,
                        )
                    )
                elif "inproc_thr" in patched_report.filename.filename:
                    data_rows.extend(
                        _extract_patched_values_from_report(
                            patched_report,
                            "throughput_mb",
                            config_id,
                            opportunity,
                            variation,
                            base_values,
                        )
                    )
                elif "benchmark_radix_tree" in patched_report.filename.filename:
                    data_rows.extend(
                        _extract_patched_values_from_report(
                            patched_report,
                            "trie_lookup_time",
                            config_id,
                            opportunity,
                            variation,
                            base_values,
                            negate_relative=True,
                        )
                    )

                    data_rows.extend(
                        _extract_patched_values_from_report(
                            patched_report,
                            "radix_tree_time",
                            config_id,
                            opportunity,
                            variation,
                            base_values,
                            negate_relative=True,
                        )
                    )

    return pd.DataFrame.from_records(data_rows)


def _get_data_single_config_duckdb(
    cs, config_id: int | None = None
) -> pd.DataFrame:
    result_files = get_processed_revisions_files(
        "duckdb",
        RunPatchedWorkloads,
        RunPatchedWorkloads.report_spec().main_report,
        get_case_study_file_name_filter(cs),
        config_id=config_id,
        only_newest=False,
    )

    if len(result_files) == 0:
        print(f"No results found for {cs.project_name} ({config_id=})")
        return pd.DataFrame()

    data_rows = []
    for result_file in result_files:
        base_values = {}
        report: DuckDBMPReport = DuckDBMPReport(result_file.full_path())

        for binary in report.binaries:
            base_report: DuckDBBenchmarkAggregate = report.baseline(binary)

            for wl in base_report.benchmarks:
                data_rows.extend(
                    [
                        {
                            "binary-wl": f"{binary}/{wl}",
                            "config_opportunity": "__baseline__",
                            "variation": None,
                            "metric": "runtime",
                            "value": base_report.measurements(wl),
                            "value_relative": None,
                            "config_id": report.filename.config_id,
                        }
                    ]
                )

                base_values[wl] = np.mean(base_report.measurements(wl))

            for patch_name in report.get_patch_names():
                patched_report = report.patched(binary, patch_name)
                opportunity, variation = extract_config_point(
                    patched_report.filename.filename
                )

                for wl in patched_report.benchmarks:
                    data_rows.extend(
                        [
                            {
                                "binary-wl": f"{binary}/{wl}",
                                "config_opportunity": opportunity,
                                "variation": variation,
                                "metric": "runtime",
                                "value": patched_report.measurements(wl),
                                "value_relative": [
                                    float((t / base_values[wl]) - 1) * -1
                                    for t in patched_report.measurements(wl)
                                ],
                                "config_id": report.filename.config_id,
                            }
                        ]
                    )

    return pd.DataFrame.from_records(data_rows)


def _get_data_single_config_default(
    cs: CaseStudy, config_id: int | None = None
) -> pd.DataFrame:
    result_files = get_processed_revisions_files(
        cs.project_name,
        TimePatchedWorkloads,
        TimePatchedWorkloads.report_spec().main_report,
        get_case_study_file_name_filter(cs),
        config_id=config_id,
        only_newest=False,
    )

    if len(result_files) == 0:
        print(f"No results found for {cs.project_name} ({config_id=})")
        return pd.DataFrame()

    data_rows = []

    for result_file in result_files:
        report: MPRTimeWLAggregate = MPRTimeWLAggregate(result_file.full_path())

        for binary in report.binaries:
            base_times = {}
            base_rss = {}
            base_report: WLTimeReportAggregate = report.baseline(binary)

            for wl in base_report.workload_names():
                data_rows.extend(
                    [
                        {
                            "binary-wl": f"{binary}/{wl}",
                            "config_opportunity": "__baseline__",
                            "variation": None,
                            "metric": "wall_clock_time",
                            "value": base_report.measurements_wall_clock_time(
                                wl
                            ),
                            "value_relative": None,
                            "config_id": report.filename.config_id,
                        },
                        {
                            "binary-wl": f"{binary}/{wl}",
                            "config_opportunity": "__baseline__",
                            "variation": None,
                            "metric": "max_resident_size",
                            "value": base_report.max_resident_sizes(wl),
                            "value_relative": None,
                            "config_id": report.filename.config_id,
                        },
                    ]
                )

                base_times[wl] = np.mean(
                    base_report.measurements_wall_clock_time(wl)
                )
                base_rss[wl] = np.mean(base_report.max_resident_sizes(wl))

            for patch_name in report.get_patch_names():
                patch_report = report.patched(binary, patch_name)
                cp = extract_config_point(patch_report.filename.filename)

                for wl in patch_report.workload_names():
                    data_rows.extend(
                        [
                            {
                                "binary-wl": f"{binary}/{wl}",
                                "config_opportunity": f"{cp[0]}",
                                "variation": cp[1].strip("_"),
                                "metric": "wall_clock_time",
                                "value": patch_report.measurements_wall_clock_time(  # noqa: E501
                                    wl
                                ),
                                "value_relative": [
                                    float((t / base_times[wl]) - 1) * -1
                                    for t in patch_report.measurements_wall_clock_time(  # noqa: E501
                                        wl
                                    )
                                ],
                                "config_id": report.filename.config_id,
                            },
                            {
                                "binary-wl": f"{binary}/{wl}",
                                "config_opportunity": f"{cp[0]}",
                                "variation": cp[1].strip("_"),
                                "metric": "max_resident_size",
                                "value": patch_report.max_resident_sizes(wl),
                                "value_relative": [
                                    float((t / base_rss[wl]) - 1) * -1
                                    for t in patch_report.max_resident_sizes(wl)
                                ],
                                "config_id": report.filename.config_id,
                            },
                        ]
                    )

    return pd.DataFrame.from_records(data_rows)


def _get_data_single_config_benchbase(
    cs: CaseStudy, config_id: int | None = None
) -> pd.DataFrame:
    result_files = get_processed_revisions_files(
        cs.project_name,
        BenchbaseHiddenConfig,
        BenchbaseHiddenConfig.report_spec().main_report,
        get_case_study_file_name_filter(cs),
        config_id=config_id,
        only_newest=False,
    )

    if len(result_files) == 0:
        print(f"No results found for {cs.project_name} ({config_id=})")
        return pd.DataFrame()

    data_rows = []
    base_data = {
        "throughput": {},
        "latency_avg": {},
    }

    for result_file in result_files:
        report: MPBenchbaseReport = MPBenchbaseReport(result_file.full_path())
        binary = report.filename.binary_name

        patch_names = report.get_patch_names()

        for base_name in report.get_base_names():
            baseline_report = report.get_baseline_for(base_name)

            if baseline_report is None:
                continue

            base_latencies = [
                lat.average_latency
                for lat in baseline_report.summary(base_name).latencies
            ]

            data_rows.extend(
                [
                    {
                        "binary-wl": f"{binary}/{base_name}",
                        "config_opportunity": "__baseline__",
                        "variation": None,
                        "metric": "throughput",
                        "value": baseline_report.summary(base_name).throughput,
                        "value_relative": None,
                        "config_id": report.filename.config_id,
                    },
                    {
                        "binary-wl": f"{binary}/{base_name}",
                        "config_opportunity": "__baseline__",
                        "variation": None,
                        "metric": "latency_avg",
                        "value": base_latencies,
                        "value_relative": None,
                        "config_id": report.filename.config_id,
                    },
                ]
            )

            base_data["throughput"][base_name] = np.mean(
                baseline_report.summary(base_name).throughput
            )
            base_data["latency_avg"][base_name] = np.mean(base_latencies)

            for patch_name in patch_names:
                patched_report = report.get_patched_for(base_name, patch_name)

                if patched_report is None:
                    continue

                cp = patch_name.split("=")[0], patch_name.split("=")[-1]

                latencies = [
                    lat.average_latency
                    for lat in patched_report.summary(base_name).latencies
                ]

                data_rows.extend(
                    [
                        {
                            "binary-wl": f"{binary}/{base_name}",
                            "config_opportunity": f"{cp[0]}",
                            "variation": cp[1],
                            "metric": "throughput",
                            "value": patched_report.summary(
                                base_name
                            ).throughput,
                            "value_relative": [
                                float(
                                    (t / base_data["throughput"][base_name]) - 1
                                )
                                for t in patched_report.summary(
                                    base_name
                                ).throughput
                            ],
                            "config_id": report.filename.config_id,
                        },
                        {
                            "binary-wl": f"{binary}/{base_name}",
                            "config_opportunity": f"{cp[0]}",
                            "variation": cp[1],
                            "metric": "latency_avg",
                            "value": latencies,
                            "value_relative": [
                                # For latency, lower is better
                                float(
                                    (t / base_data["latency_avg"][base_name])
                                    - 1
                                )
                                * -1
                                for t in latencies
                            ],
                            "config_id": report.filename.config_id,
                        },
                    ]
                )

    return pd.DataFrame.from_records(data_rows)


def _load_cached_df(
    project_name: str, config_id: int | None = None
) -> pd.DataFrame | None:
    dtypes = {
        "binary-wl": "str",
        "config_opportunity": "str",
        "variation": "str",
        "metric": "str",
        "value": "str",
        "value_relative": "str",
        "config_id": "Int64",
    }
    df = load_cached_df_or_none(
        f"{CACHE_DATA_ID}-{config_id}", project_name, dtypes
    )

    if df is None:
        return None

    # Convert columns "value" and "value_relative" back to lists
    df["value"] = df["value"].apply(ast.literal_eval)
    df["value_relative"] = df["value_relative"].apply(
        lambda x: ast.literal_eval(x) if pd.notna(x) else None
    )

    return df


def _cache_df(
    df: pd.DataFrame, project_name: str, config_id: int | None = None
) -> None:
    df_copy = df.copy()
    # Convert columns "value" and "value_relative" to string
    # to store lists in csv
    df_copy["value"] = df_copy["value"].apply(str)
    df_copy["value_relative"] = df_copy["value_relative"].apply(str)

    cache_dataframe(f"{CACHE_DATA_ID}-{config_id}", project_name, df_copy)


def get_all_data() -> pd.DataFrame:
    """
    Get all data for all projects and configuration IDs.

    This function is used to aggregate all data for all projects and
     configuration IDs into a single DataFrame.
    """
    result_df = pd.DataFrame()

    case_studies = get_loaded_paper_config().get_all_case_studies()

    for cs in case_studies:
        if cs.project_name not in _PROJECT_WORKLOADS:
            continue

        print(f"Loading data for project {cs.project_name}...")
        cs_data = aggregate_data_for_cs(cs, None)

        # Add project column as first column
        cs_data.insert(0, "project", cs.project_name)

        result_df = pd.concat([result_df, cs_data], ignore_index=True)

    return result_df.fillna({"config_id": -1})


def aggregate_data_for_cs(
    cs: CaseStudy, config_ids: list[int] | None
) -> pd.DataFrame:
    """
    Aggregate data for a single case study.

    Args:
        cs: The case study to aggregate data for.
        config_ids: A list of configuration IDs to include in the aggregation.

    Returns:
        A DataFrame containing the aggregated data.
    """
    result_df = pd.DataFrame()

    if config_ids is None:
        config_ids = cs.get_config_ids_for_revision(cs.revisions[0])

    if len(config_ids) == 0:
        config_ids = [None]

    for config_id in config_ids:
        config_df = get_data_for_single_config(cs, config_id)

        result_df = pd.concat([result_df, config_df], ignore_index=True)

    result_df = add_significance_values(result_df)

    try:
        result_df = _add_testsuite_info(result_df, cs)
    except:  # noqa: E722
        print(
            f"Could not add testsuite information for {cs.project_name}. "
            f"Filling with None."
        )
        result_df["testsuite_equivalent"] = True

    # DEBUG: Print the number of rows where testsuite_equivalent is False
    num_false = (result_df[result_df["testsuite_equivalent"] == False]).shape[0]  # noqa: E712
    print(f"Number of rows where testsuite_equivalent is False: {num_false}")

    num_none = result_df[
        (result_df["testsuite_equivalent"].isna())
        & (result_df["config_opportunity"] != "__baseline__")
    ].shape[0]
    print(
        f"Number of none-baseline rows where testsuite_equivalent is None:"
        f" {num_none}"
    )

    num_true = result_df["testsuite_equivalent"].sum()
    print(f"Number of rows where testsuite_equivalent is True: {num_true}")

    # Convert config_id to int and fill NaN with -1 for projects without configs
    result_df["config_id"] = result_df["config_id"].fillna(-1)

    # Filter out non-baseline rows where testsuite_equivalent is None
    # This indicates a failure in the testsuite run which leads to no results
    # being available for comparison.
    result_df = result_df[
        ~(
            (result_df["testsuite_equivalent"].isna())
            & (result_df["config_opportunity"] != "__baseline__")
        )
    ]

    # Generate a numeric setting_id columns
    result_df["setting_id"] = result_df.groupby(
        ["binary-wl", "metric", "config_id"]
    ).ngroup()

    # Generate numeric config_alt_id columns
    result_df["config_alt_id"] = result_df.groupby(
        ["config_opportunity", "variation"]
    ).ngroup()

    # Baseline rows have None as config_alt_id, so we can fill them with -1
    result_df["config_alt_id"] = (
        result_df["config_alt_id"].fillna(-1).astype(int)
    )

    # Only return rows where testsuite_equivalent is True or None (not False)
    return result_df[result_df["testsuite_equivalent"].isin([True, None])]


def create_config_opportunities_value_map(
    cs: CaseStudy,
) -> dict[str, dict[str, float]]:
    """Create a mapping of configuration opportunities to their values."""
    result = {}

    patches = get_all_variations_as_dict(cs)

    for patch_name, config_opportunity in patches.items():
        arg_name, values = config_opportunity
        if cs.project_name == "DunePerfRegression":
            result[f"{patch_name}_{arg_name}"] = {
                variation_value_to_str(value): value for value in values
            }
        elif cs.project_name in ["FastDownward", "mariadb"]:
            result[f"{patch_name}"] = {
                variation_value_to_str(value): value for value in values
            }
        else:
            result[arg_name] = {
                variation_value_to_str(value): value for value in values
            }

    if cs.project_name == "FastDownward":
        # Rename the key for FD
        result["preconditions"] = result["preconditions_to_test"]

    if cs.project_name == "libvpx":
        result["min_filter_pick"] = result["min_filter_level"]
        result["min_filter_search"] = result["min_filter_level"]
        result["pred_stride_rd"] = result["pred_stride"]
        result["vp9_enc_block_size"] = result["block_size"]
        result["one_pass_cq_adjust"] = result["cq_adjust"]
        result["two_pass_cq_adjust"] = result["cq_adjust"]

    return result


def add_significance_values(df: pd.DataFrame) -> pd.DataFrame:
    """Add significance values to the DataFrame."""
    if df.empty:
        return df
    # First, identify all baseline rows
    baseline_df = df[df["config_opportunity"] == "__baseline__"].set_index(
        ["binary-wl", "metric", "config_id"]
    )["value"]

    def is_significant(row):
        if row["config_opportunity"] == "__baseline__":
            return None
        baseline_value = baseline_df.loc[
            row["binary-wl"], row["metric"], row["config_id"]
        ].copy()
        return mannwhitneyu(baseline_value, row["value"])

    df["significance"] = df.apply(is_significant, axis=1)

    def cohens_d(row):
        if row["config_opportunity"] == "__baseline__":
            return None
        baseline_value = baseline_df.loc[
            row["binary-wl"], row["metric"], row["config_id"]
        ]

        def s(x1, x2):
            return np.sqrt(
                (
                    (len(x1) - 1) * np.std(x1, ddof=1) ** 2
                    + (len(x2) - 1) * np.std(x2, ddof=1) ** 2
                )
                / (len(x1) + len(x2) - 2)
            )

        return (np.mean(row["value"]) - np.mean(baseline_value)) / s(
            row["value"], baseline_value
        )

    df["cohens_d"] = df.apply(cohens_d, axis=1)

    def r(row):
        if row["config_opportunity"] == "__baseline__":
            return None
        return row["significance"].statistic / np.sqrt(
            len(row["value"])
            + len(
                baseline_df.loc[
                    row["binary-wl"], row["metric"], row["config_id"]
                ]
            )
        )

    df["r"] = df.apply(r, axis=1)

    df["effect_size"] = df["r"].apply(
        lambda x: EffectSize.interpret(x) if pd.notna(x) else EffectSize.NONE
    )

    return df


def get_regressing_configs(
    cs: CaseStudy,
) -> dict[str, dict[int, list[tuple[str, str, float]]]]:
    """
    Identifies all configurations that regress.

    Returns a dictionary with the following structure:
    {
        {metric}: {
            {config_id}: [
                ({binary-wl}, {config_opportunity}, {variation}),
                ...
            ],
            ...
        },
        ...
    }

    That is:
    For each metric, per config_id, a list of tuples containing the binary-wl,
     config_opportunity, and variation that regress.
    """
    str_val_map = create_config_opportunities_value_map(cs)

    full_data = aggregate_data_for_cs(cs, None)

    config_ids = full_data["config_id"].unique()

    result = {}

    for metrics in full_data["metric"].unique():
        result[metrics] = defaultdict(dict)

        for config_id in config_ids:
            result[metrics][config_id] = []

            config_data = full_data[
                (full_data["config_id"] == config_id)
                & (full_data["metric"] == metrics)
            ]

            for wl in config_data["binary-wl"].unique():
                wl_data = config_data[config_data["binary-wl"] == wl]

                baseline_data = wl_data[
                    wl_data["config_opportunity"] == "__baseline__"
                ]["value"].tolist()[0]

                for config_opportunity in wl_data[
                    "config_opportunity"
                ].unique():
                    if config_opportunity == "__baseline__":
                        continue

                    config_opportunity_data = wl_data[
                        wl_data["config_opportunity"] == config_opportunity
                    ]

                    for variation in config_opportunity_data[
                        "variation"
                    ].unique():
                        variation_data = config_opportunity_data[
                            config_opportunity_data["variation"] == variation
                        ]["value"].tolist()[0]

                        ttest_res = ttest_ind(baseline_data, variation_data)

                        if ttest_res.pvalue > 0.05:
                            continue

                        # rel_data = config_opportunity_data[
                        #    config_opportunity_data["variation"] == variation
                        # ]["value_relative"].tolist()[0]

                        result[metrics][config_id].append(
                            (
                                wl,
                                config_opportunity,
                                str_val_map[config_opportunity][variation],
                            )
                        )

    return result


class EffectSize(float, Enum):
    """
    Enum for effect size interpretation according to Sawilowsky [1].

    [1] Sawilowsky, S. S. (2009). "New effect size rules of thumb"
    Journal of Modern Applied Statistical Methods, 8(2), 597-599.
    """

    NONE = 0.0
    VERY_SMALL = 0.01
    SMALL = 0.2
    MEDIUM = 0.5
    LARGE = 0.8
    VERY_LARGE = 1.2
    HUGE = 2.0

    @classmethod
    def interpret(cls, effect_size: float) -> 'EffectSize':
        """Interprets a float as an effect size."""
        abs_effect_size = abs(effect_size)

        for effect in reversed(cls):
            if abs_effect_size >= effect.value:
                return effect
        return cls.NONE
