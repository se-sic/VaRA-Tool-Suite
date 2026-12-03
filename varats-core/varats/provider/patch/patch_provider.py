"""
Module for the :class:`PatchProvider`.

The patch provider enables users to query patches for project, which can be
applied during an experiment to alter the state of the project.
"""

import typing as tp
import warnings
from pathlib import Path

import benchbuild as bb
import yaml
from benchbuild.project import Project
from benchbuild.source.base import target_prefix
from yaml import YAMLError

from varats.project.project_util import get_local_project_repo
from varats.provider.provider import Provider, ProviderType
from varats.utils.filesystem_util import lock_file
from varats.utils.git_commands import fetch_repository, pull_current_branch
from varats.utils.git_util import (
    CommitHash,
    RepositoryHandle,
    ShortCommitHash,
    get_all_revisions_between,
    get_initial_commit,
)
from varats.utils.settings import bb_cfg, bb_cfg_context, vara_cfg


class Patch:
    """A class for storing a single project-specific Patch."""

    def __init__(
        self,
        project_name: str,
        shortname: str,
        description: str,
        path: Path,
        valid_revisions: set[CommitHash] | None = None,
        tags: set[str] | None = None,
        feature_tags: set[str] | None = None,
        regression_severity: int | None = None,
    ) -> None:
        """
        Initialize a patch class.

        Args:
            project_name: Project name that this patch belongs to
            shortname: Short name to uniquely identify a patch
            description: Textual description of the patch
            path: Path to the patch file
            valid_revisions: List of revisions that the patch is applicable to
            tags: Tags of the patch
            feature_tags: Feature specific tags of a patch
                          (Used for PatchConfiguration)
            regression_severity: Regression severity in milliseconds
                                 (If applicable)
        """
        self.project_name: str = project_name
        self.shortname: str = shortname
        self.description: str = description
        self.path: Path = path
        self.valid_revisions: set[CommitHash] = valid_revisions or set()
        self.tags: set[str] = tags or set()
        self.feature_tags: set[str] = feature_tags or set()
        self.regression_severity: int | None = regression_severity

    @staticmethod
    def from_yaml(yaml_path: Path) -> 'Patch':
        """Creates a Patch from a YAML file."""
        yaml_dict = yaml.safe_load(yaml_path.read_text())

        project_name = yaml_dict["project_name"]
        shortname = yaml_dict["shortname"]
        description = yaml_dict["description"]
        path = yaml_dict["path"]
        # Convert to full qualified path, as we know that path is relative to
        # the yaml info file.
        path = yaml_path.parent / path

        tags = yaml_dict.get("tags")
        feature_tags = yaml_dict.get("feature_tags")

        project_repo = get_local_project_repo(project_name)

        def parse_revisions(rev_dict: dict[str, tp.Any]) -> set[CommitHash]:
            res: set[CommitHash] = set()

            if "single_revision" in rev_dict:
                if isinstance(rev_dict["single_revision"], str):
                    res.add(ShortCommitHash(rev_dict["single_revision"]))
                else:
                    res.update(
                        [
                            ShortCommitHash(r)
                            for r in rev_dict["single_revision"]
                        ]
                    )

            if "revision_range" in rev_dict:
                rev_ranges = rev_dict["revision_range"]
                if not isinstance(rev_ranges, list):
                    rev_ranges = [rev_ranges]
                for rev_range in rev_ranges:
                    end_rev = rev_range.get("end", "")
                    res.update(
                        get_all_revisions_between(
                            project_repo,
                            rev_range["start"],
                            end_rev,
                            ShortCommitHash,
                        )
                    )

            return res

        include_revisions: set[CommitHash]
        if "include_revisions" in yaml_dict:
            include_revisions = parse_revisions(yaml_dict["include_revisions"])
        else:
            include_revisions = set(
                get_all_revisions_between(
                    project_repo,
                    get_initial_commit(project_repo).hash,
                    "",
                    ShortCommitHash,
                )
            )

        if "exclude_revisions" in yaml_dict:
            include_revisions.difference_update(
                parse_revisions(yaml_dict["exclude_revisions"])
            )

        regression_severity: int | None
        if "regression_severity" in yaml_dict:
            regression_severity = yaml_dict["regression_severity"]
        else:
            regression_severity = None

        return Patch(
            project_name,
            shortname,
            description,
            path,
            include_revisions,
            tags,
            feature_tags,
            regression_severity,
        )

    def __repr__(self) -> str:
        """Return raw string representation of the patch."""
        return str(self)

    def __str__(self) -> str:
        """Return a string representation of the patch."""
        valid_revs = (
            [str(r) for r in self.valid_revisions]
            if self.valid_revisions
            else []
        )
        return f"""Patch(
    ProjectName: {self.project_name}
    Shortname: {self.shortname}
    Path: {self.path}
    ValidRevs: {valid_revs}
)
"""

    def __hash__(self) -> int:
        """Return hash from the patch."""
        hash_args = [self.shortname, self.path]
        if self.tags:
            hash_args += tuple(self.tags)
        if self.feature_tags:
            hash_args += tuple(self.feature_tags)

        return hash(tuple(hash_args))


class PatchSet:
    """
    PatchSet class.

    A PatchSet is a storage container for project specific patches that can
    easily be accessed via the tags of a patch.
    """

    def __init__(self, patches: set[Patch] | frozenset[Patch]) -> None:
        """Initialize a PatchSet with a set of patches."""
        self.__patches: frozenset[Patch] = frozenset(patches)

    def __iter__(self) -> tp.Iterator[Patch]:
        """Return Iterator for the PatchSet."""
        return self.__patches.__iter__()

    def __contains__(self, value: tp.Any) -> bool:
        """Checks existence of given value inside the PatchSet."""
        return self.__patches.__contains__(value)

    def __len__(self) -> int:
        """Return the number of patches in the PatchSet."""
        return len(self.__patches)

    def __getitem__(self, tags: str | tp.Iterable[str]) -> 'PatchSet':
        """
        Overrides the bracket operator of a PatchSet.

        Returns a PatchSet, such that all patches include all the tags given
        """
        # to do: Discuss if we really want this. Currently this is an "all_of"
        # access We could consider to remove the bracket operator and only
        # provide the all_of/any_of accessors as it would be clearer what the
        # exact behavior is

        # Trick to handle correct set construction if just a single tag is given
        if isinstance(tags, str):
            tags = [tags]

        tag_set = set(tags)
        res_set = set()

        for patch in self.__patches:
            if tag_set.issubset(patch.tags):
                res_set.add(patch)

        return PatchSet(res_set)

    def __and__(self, rhs: "PatchSet") -> "PatchSet":
        """Return the intersection between this and given PatchSet."""
        return PatchSet(self.__patches.intersection(rhs.__patches))

    def __or__(self, rhs: "PatchSet") -> "PatchSet":
        """Implementing the union of two sets."""
        return PatchSet(self.__patches.union(rhs.__patches))

    def any_of(self, tags: str | tp.Iterable[str]) -> "PatchSet":
        """
        any_of.

        Returns a patch set with patches containing at least one of the given
        tags.
        """
        # Trick to handle just a single tag being passed
        if isinstance(tags, str):
            tags = [tags]

        result: set[Patch] = set()
        for patch in self:
            if any(tag in patch.tags for tag in tags):
                result.add(patch)

        return PatchSet(result)

    def all_of(self, tags: str | tp.Iterable[str]) -> "PatchSet":
        """
        Returns a patch set with patches containing all the given tags.

        Equivalent to bracket operator (__getitem__)
        """
        return self[tags]

    def any_of_features(self, feature_tags: tp.Iterable[str]) -> "PatchSet":
        """
        any_of_features.

        Returns a patch set with patches containing at least one of the given
        feature tags.
        """
        tag_set = set(feature_tags)
        result: set[Patch] = set()
        for patch in self:
            if patch.feature_tags.intersection(tag_set):
                result.add(patch)

        return PatchSet(result)

    def all_of_features(
        self, feature_tags: str | tp.Iterable[str]
    ) -> "PatchSet":
        """
        all_of_features.

        Returns a patch set with patches containing all the given feature
        tags.
        """
        tag_set = set(feature_tags)
        result: set[Patch] = set()
        for patch in self:
            if tag_set.issubset(patch.feature_tags):
                result.add(patch)

        return PatchSet(result)

    def __hash__(self) -> int:
        """Return the hash of the PatchSet."""
        return hash(self.__patches)

    def __repr__(self) -> str:
        """Return string representation of the PatchSet."""
        repr_str = ", ".join([f"{k.shortname}" for k in self.__patches])

        return f"PatchSet({{{repr_str}}})"


class PatchProvider(Provider):
    """A provider for getting patch files for a certain project."""

    def __init__(self, project: type[Project]) -> None:
        """Initialize a patch provider for a given project."""
        super().__init__(project)

        # Accessing the configuration (.yml) file
        cfg = vara_cfg()

        repo_cfgs = cfg["patch_provider"]["repositories"].value
        local_cfgs = cfg["patch_provider"]["local_folders"].value or []

        self.verify(True, repo_cfgs, local_cfgs, self.project.NAME)

        self.__patches: set[Patch] = set()

        # Update repository to have all upstream changes.
        project_repo = get_local_project_repo(self.project.NAME)
        fetch_repository(project_repo)

        for repo_cfg in repo_cfgs:
            patches_dir = self._get_patches_directory_from_repository(repo_cfg)
            self.__patches.update(
                self._parse_patches_from_directory(patches_dir)
            )

        for local_cfg in local_cfgs:
            local_source = Path(str(local_cfg["path"]))
            if not local_source.is_dir():
                warnings.warn(
                    f"Could not find local patch source: '{local_source}'."
                )
                continue

            patches_dir = self._get_patches_directory_from_local_repository(
                local_source, local_cfg.get("link_name")
            )
            self.__patches.update(
                self._parse_patches_from_directory(patches_dir)
            )

    @classmethod
    def verify(
        cls,
        across_sources: bool,
        repo_cfgs: list[dict[str, tp.Any]] | None = None,
        local_cfgs: list[dict[str, tp.Any]] | None = None,
        project_name: str | None = None,
    ) -> None:
        """
        Verify that patch shortnames are unique within each project.

        Every subfolder of a patch source is treated as a project.

        Args:
            across_sources: if ``False``, uniqueness is only checked within each
                            single source; if ``True``, shortnames of a project
                            must also be distinct between all sources
            repo_cfgs: patch repository configs, defaults to the vara config
            local_cfgs: local patch folder configs, defaults to the vara config
            project_name: if given, only this project is verified

        Raises:
            ValueError: if a shortname occurs more than once in a project
        """
        if repo_cfgs is None or local_cfgs is None:
            cfg = vara_cfg()
            if repo_cfgs is None:
                repo_cfgs = cfg["patch_provider"]["repositories"].value
            if local_cfgs is None:
                local_cfgs = cfg["patch_provider"]["local_folders"].value

        # Maps (project, shortname) -> info files, shared between sources if
        # across_sources
        seen: dict[tuple[str, str], list[Path]] = {}
        duplicates: list[str] = []

        def collect_duplicates() -> None:
            for (project, name), paths in seen.items():
                if len(paths) > 1:
                    duplicates.append(
                        f"project '{project}', shortname '{name}': "
                        f"{', '.join(str(p) for p in paths)}"
                    )
            seen.clear()

        def check_source(source_root: Path) -> None:
            if not source_root.is_dir():
                return

            for project_dir in sorted(source_root.iterdir()):
                if not project_dir.is_dir() or project_dir.name.startswith("."):
                    continue
                if project_name and project_dir.name != project_name:
                    continue

                for info_path in sorted(project_dir.rglob("*.info")):
                    try:
                        info = yaml.safe_load(info_path.read_text())
                    except YAMLError:
                        continue
                    if not isinstance(info, dict) or "shortname" not in info:
                        continue
                    key = (project_dir.name, str(info["shortname"]))
                    seen.setdefault(key, []).append(info_path)

            if not across_sources:
                collect_duplicates()

        for repo_cfg in repo_cfgs or []:
            check_source(cls._get_source_root_from_repository(repo_cfg))

        for local_cfg in local_cfgs or []:
            local_source = Path(str(local_cfg["path"]))
            if not local_source.is_dir():
                continue
            check_source(
                cls._get_source_root_from_local_repository(
                    local_source, local_cfg.get("link_name")
                )
            )

        if across_sources:
            collect_duplicates()

        if duplicates:
            details = "\n".join(f"  {d}" for d in duplicates)
            raise ValueError(f"Duplicate patch shortnames found:\n{details}")

    def get_by_shortname(self, shortname: str) -> Patch | None:
        """
        Returns a patch with a specific shortname, if such a patch exists.

        None otherwise
        """
        for patch in self.__patches:
            if patch.shortname == shortname:
                return patch

        return None

    def get_patches_for_revision(self, revision: CommitHash) -> PatchSet:
        """Returns all patches that are valid for the given revision."""
        return PatchSet(
            {p for p in self.__patches if revision in p.valid_revisions}
        )

    @classmethod
    def create_provider_for_project(
        cls: type[ProviderType], project: type[Project]
    ) -> 'PatchProvider':
        """
        Creates a provider instance for the given project.

        Note:
            A provider may not contain any patches at all if there are no
            existing patches for a project

        Returns:
            a provider instance for the given project
        """
        return PatchProvider(project)

    @classmethod
    def create_default_provider(
        cls: type[ProviderType], project: type[Project]
    ) -> 'PatchProvider':
        """
        Creates a default provider instance that can be used with any project.

        Returns:
            a default provider instance
        """
        return PatchProvider(project)

    def _get_patches_directory_from_repository(
        self, repo_cfg: dict[str, tp.Any]
    ) -> Path:
        """Fetch a configured patch repository and return its project folder."""
        return (
            self._get_source_root_from_repository(repo_cfg) / self.project.NAME
        )

    @classmethod
    def _get_source_root_from_repository(
        cls, repo_cfg: dict[str, tp.Any]
    ) -> Path:
        """Fetch a configured patch repository and return its root folder."""
        patch_source = bb.source.Git(
            remote=str(repo_cfg["remote"]),
            local=str(repo_cfg["local"]),
            refspec=str(repo_cfg.get("refspec", "HEAD")),
            limit=None,
            shallow=False,
        )

        patch_sources_tmp_dir = Path(str(bb_cfg()["tmp_dir"])) / "patch-sources"
        with bb_cfg_context(tmp_dir=str(patch_sources_tmp_dir)):
            cls._update_local_patches_repo(patch_source)
            repo = cls._get_patches_repository(patch_source)

        return repo.worktree_path

    def _get_patches_directory_from_local_repository(
        self, local_source: Path, link_name: str | None = None
    ) -> Path:
        """Link a local patch repository and return its project folder."""
        return (
            self._get_source_root_from_local_repository(local_source, link_name)
            / self.project.NAME
        )

    @classmethod
    def _get_source_root_from_local_repository(
        cls, local_source: Path, link_name: str | None = None
    ) -> Path:
        """Link a local patch repository into BenchBuild's patch cache."""
        local_repository = local_source.resolve()
        if not local_repository.is_dir():
            raise ValueError(
                f"Local patch source does not exist: '{local_source}'."
            )

        patch_sources_dir = Path(str(bb_cfg()["tmp_dir"])) / "patch-sources"
        source_link = patch_sources_dir / (link_name or local_source.name)

        with lock_file(source_link.with_suffix(".lock")):
            if source_link.is_symlink():
                if source_link.resolve() != local_repository:
                    raise FileExistsError(
                        f"Patch source link '{source_link}' points to "
                        f"'{source_link.resolve()}', not '{local_repository}'."
                    )
            elif source_link.exists():
                raise FileExistsError(
                    f"Patch source path already exists: '{source_link}'."
                )
            else:
                source_link.parent.mkdir(parents=True, exist_ok=True)
                source_link.symlink_to(
                    local_repository, target_is_directory=True
                )

        return source_link

    @staticmethod
    def _parse_patches_from_directory(patches_dir: Path) -> set[Patch]:
        """Parse all patch info files in a project's patch directory."""
        if not patches_dir.is_dir():
            warnings.warn(f"Could not find patches directory: '{patches_dir}'.")
            return set()

        patches: set[Patch] = set()
        for info_path in patches_dir.rglob("*.info"):
            try:
                patches.add(Patch.from_yaml(info_path))
            except YAMLError:
                warnings.warn(f"Unable to parse patch info in: `{info_path}`")

        return patches

    @classmethod
    def _get_patches_repository(
        cls, patch_source: bb.source.Git
    ) -> RepositoryHandle:
        return RepositoryHandle(Path(target_prefix()) / patch_source.local)

    @classmethod
    def _update_local_patches_repo(cls, patch_source: bb.source.Git) -> None:
        lock_path = Path(target_prefix()) / (str(patch_source.local) + ".lock")

        with lock_file(lock_path):
            patch_source.fetch()
            pull_current_branch(cls._get_patches_repository(patch_source))
