"""Project file for 7zip."""

# Renaming the module would break existing imports of it.
# ruff: noqa: N999

import typing
import typing as tp
from pathlib import Path

import benchbuild as bb
from benchbuild.command import SourceRoot, WorkloadSet
from benchbuild.source import HTTPMultiple
from benchbuild.utils.settings import get_number_of_jobs
from plumbum import ProcessExecutionError, local

from varats.experiment.workload_util import (
    ConfigParams,
    RSBinary,
    WorkloadCategory,
)
from varats.paper.paper_config import PaperConfigSpecificGit
from varats.project.patch_variation_source import PatchVariationSource
from varats.project.project_domain import ProjectDomains
from varats.project.project_util import (
    BinaryType,
    ProjectBinaryWrapper,
    RevisionBinaryMap,
    get_local_project_repo,
    verify_binaries,
)
from varats.project.sources import FeatureSource, HTTPUnzip
from varats.project.varats_command import VCommand
from varats.project.varats_project import VProject
from varats.utils.git_util import ShortCommitHash
from varats.utils.settings import bb_cfg
from varats.utils.testsuite_utils import TestResult


class SevenZip(VProject):
    """Compression and decompression tool SevenZip (fetched by Git)."""

    __COUNTRIES_SOURCE_FILES: typing.ClassVar = [
        "countries-land-1m.geo.json",
        "countries-land-10m.geo.json",
        "countries-land-100m.geo.json",
        "countries-land-10km.geo.json",
        "countries-land-1km.geo.json",
        "countries-land-250m.geo.json",
        "countries-land-25m.geo.json",
        "countries-land-2km5.geo.json",
        "countries-land-2m5.geo.json",
        "countries-land-500m.geo.json",
        "countries-land-50m.geo.json",
        "countries-land-5km.geo.json",
        "countries-land-5m.geo.json",
    ]

    NAME = '7zip'
    GROUP = 'cpp_projects'
    DOMAIN = ProjectDomains.COMPRESSION

    SOURCE: typing.ClassVar = [
        PaperConfigSpecificGit(
            project_name="7zip",
            remote="https://github.com/mcmilk/7-Zip.git",
            local="7zip",
            refspec="origin/HEAD",
            limit=None,
            shallow=False,
        ),
        FeatureSource(),
        PatchVariationSource(),
        HTTPMultiple(
            local="geo-maps",
            remote={
                "1.0": "https://github.com/simonepri/geo-maps/releases/"
                "download/v0.6.0"
            },
            files=__COUNTRIES_SOURCE_FILES,
        ),
        HTTPUnzip(
            local="silesia.zip",
            remote={"1.0": "http://sun.aei.polsl.pl/~sdeor/corpus/silesia.zip"},
        ),
        HTTPUnzip(
            local="lukas_2d_16_dicom.zip",
            remote={
                "1.0": "http://www.data-compression.info/files/corpora/lukas_2d_16_dicom.zip"
            },
        ),
        HTTPUnzip(
            local="enwik8.zip",
            remote={"1.0": "https://mattmahoney.net/dc/enwik8.zip"},
        ),
        # TODO: Compressed Data for decompression workload ?  # noqa: FIX002
    ]

    WORKLOADS: typing.ClassVar = {
        WorkloadSet(WorkloadCategory.SMALL): [
            VCommand(
                SourceRoot("7zip") / RSBinary("7zz"),
                ConfigParams(),
                "geo-maps/countries-land-100m.geo.json.7z",
                "--",
                "geo-maps/countries-land-100m.geo.json",
                label="countries-100m-geo",
                creates=[
                    "geo-maps/countries-land-100m.geo.json.7z",
                ],
                requires_all_args={"a"},
            ),
            # TODO: Decompression workload ?  # noqa: FIX002
        ],
        WorkloadSet(WorkloadCategory.MEDIUM): [
            VCommand(
                SourceRoot("7zip") / RSBinary("7zz"),
                ConfigParams(),
                "geo-maps/countries-land-10m.geo.json.7z",
                "--",
                "geo-maps/countries-land-10m.geo.json",
                label="countries-10m-geo",
                creates=[
                    "geo-maps/countries-land-10m.geo.json.7z",
                ],
                requires_all_args={"a"},
            ),
            VCommand(
                SourceRoot("7zip") / RSBinary("7zz"),
                ConfigParams(),
                "geo-maps/countries-land-250m.geo.json.7z",
                "--",
                "geo-maps/countries-land-250m.geo.json",
                label="countries-250m-geo",
                creates=[
                    "geo-maps/countries-land-250m.geo.json.7z",
                ],
                requires_all_args={"a"},
            ),
            VCommand(
                SourceRoot("7zip") / RSBinary("7zz"),
                ConfigParams(),
                "silesia.7z",
                "--",
                "silesia.zip/",
                label="silesia",
                creates=[
                    "silesia.7z",
                ],
                requires_all_args={"a"},
            ),
            VCommand(
                SourceRoot("7zip") / RSBinary("7zz"),
                ConfigParams(),
                "lukas_2d_16_dicom.7z",
                "--",
                "lukas_2d_16_dicom.zip/",
                label="lukas-2d-16-dicom",
                creates=[
                    "lukas_2d_16_dicom.7z",
                ],
                requires_all_args={"a"},
            ),
            VCommand(
                SourceRoot("7zip") / RSBinary("7zz"),
                ConfigParams(),
                "enwik8.7z",
                "--",
                "enwik8.zip/enwik8",
                label="enwik8",
                creates=[
                    "enwik8.7z",
                ],
                requires_all_args={"a"},
            ),
            # TODO: Decompression workload ?  # noqa: FIX002
        ],
        WorkloadSet(WorkloadCategory.LARGE): [
            VCommand(
                SourceRoot("7zip") / RSBinary("7zz"),
                ConfigParams(),
                "geo-maps/countries-land-1m.geo.json.7z",
                "--",
                "geo-maps/countries-land-1m.geo.json",
                label="countries-1m-geo",
                creates=[
                    "geo-maps/countries-land-1m.geo.json.7z",
                ],
                requires_all_args={"a"},
            ),
            # TODO: Decompression workload ?  # noqa: FIX002
        ],
    }

    @staticmethod
    def binaries_for_revision(
        revision: ShortCommitHash,
    ) -> list[ProjectBinaryWrapper]:
        """Return the binaries available for the given revision."""
        binary_map = RevisionBinaryMap(get_local_project_repo(SevenZip.NAME))

        binary_map.specify_binary(
            'CPP/7zip/Bundles/Alone2/_o/7zz',
            BinaryType.EXECUTABLE,
        )
        return binary_map[revision]

    def run_tests(self) -> None:
        """Run the tests of the project (not implemented)."""

    def compile(self) -> None:
        """Compile the project."""
        zip7_source = Path(self.source_of_primary)
        cc_compiler = bb.compiler.cc(self)
        cxx_compiler = bb.compiler.cxx(self)

        make = local["make"]

        with (
            local.cwd(zip7_source / "CPP" / "7zip" / "Bundles" / "Alone2"),
            local.env(CC=str(cc_compiler), CXX=str(cxx_compiler)),
        ):
            bb.watch(make)(
                "-f", "makefile.gcc", "-j", get_number_of_jobs(bb_cfg())
            )

        with local.cwd(zip7_source):
            verify_binaries(self)

    def recompile(self) -> None:
        """Recompile the project."""
        self.compile()

    # Testsuite Protocol
    def prepare_test_environment(self) -> None:
        """Prepare the test environment (nothing required)."""

    def build_tests(self) -> None:
        """Build the tests by compiling the project."""
        self.compile()

    def run_testsuite(
        self,
        test_report_path: Path | None = None,  # noqa: ARG002
        tests_to_run: tp.Iterable[str] | None = None,
        tests_to_exclude: tp.Iterable[str] | None = None,
    ) -> dict[str, TestResult] | None:
        """Run end-to-end compression tests on the geo-maps files."""
        test_results: dict[str, TestResult] = {}

        for test_name in self.get_test_names():
            if tests_to_run and test_name not in tests_to_run:
                continue
            if tests_to_exclude and test_name in tests_to_exclude:
                continue

            source_file = Path("geo-maps") / test_name
            result = self.__end_to_end_test(source_file)
            test_results[test_name] = result

        return test_results

    def get_test_names(self) -> list[str]:
        """Return the names of the available end-to-end tests."""
        return self.__COUNTRIES_SOURCE_FILES

    def __end_to_end_test(self, file: Path) -> TestResult:
        """
        Run an end-to-end test for the given file.

        The end-to-end test compresses and then decompresses the file and checks
        if the original file is restored correctly.
        """
        print("Running end-to-end test for", file)
        binary = self.binaries[0]

        compressed_file = file.with_suffix(file.suffix + ".7z")

        # Compress the file
        compress_cmd = local[f"7zip/{binary.path}"][
            "a", str(compressed_file), str(file)
        ]

        try:
            compress_cmd()
        except ProcessExecutionError as pe:
            print("Error during compression of", file)
            print(pe)
            return TestResult.FAILED

        # Check integrity of the compressed file
        test_cmd = local[f"7zip/{binary.path}"]["t", str(compressed_file)]
        try:
            test_cmd()
        except ProcessExecutionError:
            print("Integrity test failed for", compressed_file)
            return TestResult.FAILED

        # Decompress the file
        Path("decompressed").mkdir(parents=True, exist_ok=True)
        decompressed_file = Path("decompressed") / file
        decompressed_file.parent.mkdir(parents=True, exist_ok=True)
        decompress_cmd = local[f"7zip/{binary.path}"][
            "x", str(compressed_file), "-o" + "decompressed"
        ]

        try:
            decompress_cmd()
        except ProcessExecutionError:
            print("Error during decompression of", compressed_file)
            return TestResult.FAILED

        # Verify that the decompressed file matches the original
        if file.read_bytes() != decompressed_file.read_bytes():
            print("Decompressed file does not match original for", file)
            return TestResult.FAILED

        # Cleanup
        compressed_file.unlink(missing_ok=True)
        decompressed_file.unlink(missing_ok=True)

        return TestResult.PASSED
