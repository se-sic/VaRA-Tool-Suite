Managing Patch Sources with vara-patches
========================================

**vara-patches** is a tool for managing the patch sources that VaRA-TS uses to provide patches for projects, and for verifying that the patches in these sources are consistent.

Overview
--------

Patches are provided by *patch sources*. VaRA-TS supports two kinds of patch sources:

- **Git repositories**, which are registered with **vara-patches** (or in the VaRA configuration) and fetched automatically.
- **Local folders**, which are configured in the VaRA configuration file and linked into BenchBuild's patch cache.

Instead of modifying the default patch repository, you can add your own sources and use them side by side.

Patch Source Structure
----------------------

Every patch source contains one folder per project. The folder name must match the name of the project. A project folder may contain nested folders to organize the patches:

.. code-block:: text

    your-patch-source/
    ├── project1/
    │   ├── patch_a/
    │   │   ├── a.info            # Patch description
    │   │   └── a.patch           # The patch itself
    │   └── classification_1/
    │       └── patch_b/
    │           ├── b.info
    │           └── b.patch
    └── project2/
        └── ...

Each patch is described by an ``.info`` file in YAML format:

.. code-block:: yaml

    project_name: project1
    shortname: a
    description: Textual description of the patch.
    path: a.patch                 # Relative to the .info file
    include_revisions:            # Optional
      single_revision: "0000000000000000000000000000000000000000"

The ``shortname`` identifies a patch and **must be unique within a project** (see :ref:`verify-patch-sources`).

Usage
-----

List Patch Sources
..................

To list all registered patch repositories:

.. code-block:: console

    vara-patches list

Each line shows the local name, the remote and the refspec of a source:

.. code-block:: console

    patch-configurations    https://github.com/se-sic/vara-project-patches.git    origin/HEAD

Register a Patch Repository
...........................

To register a patch repository:

.. code-block:: console

    vara-patches register PATH [LOCAL] [REFSPEC]

- ``PATH``: remote or path of the Git repository
- ``LOCAL``: name of the local checkout (default: name of the repository)
- ``REFSPEC``: branch or reference to use (default: ``origin/HEAD``)

.. code-block:: console

    vara-patches register https://github.com/your-name/your-patches.git

**Success Output:**

.. code-block:: console

    Registered patch source 'your-patches'.

A source is rejected if a source with the same local name or remote is already registered.

Unregister a Patch Repository
.............................

To remove a patch repository, pass either its local name or its path:

.. code-block:: console

    vara-patches unregister your-patches

If no registered source matches, the command fails with ``No patch source matches 'your-patches'.``

.. _verify-patch-sources:

Verify Patch Sources
....................

Shortnames must be unique within a project, otherwise patches cannot be identified clearly. To check all patch sources:

.. code-block:: console

    vara-patches verify local
    vara-patches verify across

``locality`` selects how the shortnames are compared. In both cases, every folder of a source is treated as a project, nested folders are searched, and the same shortname may be used by *different* projects.

.. list-table::
   :header-rows: 1

   * - locality
     - Description
   * - ``local``
     - Checks whether shortnames are unique within each source.
   * - ``across``
     - Checks whether shortnames of a project are unique across **all** sources, Git repositories as well as local folders.

If everything is fine, the command prints:

.. code-block:: console

    All patch shortnames are unique.

Otherwise, all duplicates of all projects are collected and reported together, so they can be fixed at once:

.. code-block:: console

    Error: Duplicate patch shortnames found:
      project 'project1', shortname 'a': /path/to/source/project1/patch_a/a.info, /path/to/source/project1/classification_1/patch_b/b.info



Configuration
-------------

Patch sources are stored in the ``patch_provider`` section of the VaRA configuration file (``$VARATS_ROOT/.varats.yaml``):

.. code-block:: yaml

    patch_provider:
      repositories:
        - remote: https://github.com/se-sic/vara-project-patches.git
          local: patch-configurations
          refspec: origin/HEAD
      local_folders:
        - path: /path/to/local_patches
          link_name: local_patches    # Optional

Repositories are managed with **vara-patches**. Local folders have to be added by editing the configuration file directly. ``link_name`` is the name under which the folder is linked into the patch cache and defaults to the folder name.
