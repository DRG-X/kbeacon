# Workspace intelligence

`scan_workspace(root)` inventories ROS package manifests and relevant files under an explicit local workspace root. It records build types, dependency conditions and versions, group memberships, and possible local dependency edges. Invalid or duplicate manifests appear in `scan.issues`. Package and file paths are relative to the supplied root.

`extract_code_graph(scan)` finds ROS call sites in UTF-8 Python and C++ sources using Tree-sitter. It returns the shared `lens_core.models.CodeEntity` records with relative file paths, one-based line and byte column anchors, confidence, and available QoS and callback-group details. It can resolve ordinary string literals, simple Python module and class constants, Python f-strings with known values, and simple C++ top-level `constexpr` string bindings. Other name expressions retain their source text with `dynamic=True`.

```python
from lens_workspace import extract_code_graph, scan_workspace

scan = scan_workspace("/path/to/colcon-workspace")
graph = extract_code_graph(scan)
for entity in graph.entities:
    print(entity.kind, entity.resolved_name, entity.file, entity.line)
```

The scanner checks basic manifest structure and records package metadata without running workspace code. It skips symbolic links, ROS ignore markers, root build outputs, and secret paths. Manifest parsing rejects document types and applies a size limit. Source reads are bounded and stay under the workspace root. YAML and URDF entries are file inventory candidates.

When the server is configured with a workspace root, local file events invalidate its inventory and code graph after 300 ms of quiet. The scanner reuses the same confinement rules on refresh. Code extraction reuses the previous parse for each source file whose securely read bytes match. The Workspace screen checks for updates once a second and supports an immediate manual rescan. Acceptance and timing

## Upstream references

- ROS package formats and conditional declarations. [REP 149](https://github.com/ros-infrastructure/rep/blob/11ca24a41f31480dfb9562ba99f2a5b93d3ebda5/rep-0149.rst)
- Colcon ROS discovery and recursive discovery, Apache-2.0. The scanner keeps conditions unevaluated and stays within the selected root. [ROS package discovery](https://github.com/colcon/colcon-ros/blob/2fed0120090e0ec478cce42706c851d7db8711a1/colcon_ros/package_identification/ros.py) · [Recursive discovery](https://github.com/colcon/colcon-recursive-crawl/blob/645281d4233a6b909fa9546a5bf360d39a715a7f/colcon_recursive_crawl/package_discovery/recursive_crawl.py)
- Catkin package parsing, BSD-3-Clause, was considered. Its dependency tree includes Docutils, whose distribution includes GPL-3.0 components. The scanner uses the Python standard library for manifest parsing. [Catkin source](https://github.com/ros-infrastructure/catkin_pkg/blob/de8b53fad247540f7c3112ff0c4478d847372c54/src/catkin_pkg/package.py) · [Docutils distribution](https://pypi.org/project/docutils/0.23/)
- Tree-sitter dependencies are MIT. The binding is pinned to `0.25.2` to retain Python 3.10 support. The C++ grammar's latest published version is `0.23.4`, first uploaded in November 2024. [Python binding](https://github.com/tree-sitter/py-tree-sitter/tree/e2a5b21449c30c6a4fb49a55567a4699c3271f10) · [Python grammar](https://github.com/tree-sitter/tree-sitter-python/tree/d326e4cad262cf681656e130960e49dfc04c03ea) · [C++ grammar](https://github.com/tree-sitter/tree-sitter-cpp/tree/f41e1a044c8a84ea9fa8577fdd2eab92ec96de02) · [C++ grammar releases](https://pypi.org/project/tree-sitter-cpp/0.23.4/#files)
