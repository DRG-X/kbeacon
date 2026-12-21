# Labelled code-graph corpus

The corpus contains 16 original ROS source samples, eight Python and eight C++. The test creates a separate ament package manifest for each sample in a temporary workspace and runs the normal scanner and extractor over it. It reads the sources without importing, building or executing them. The samples are static-analysis fixtures and have no colcon build acceptance result.

Run the focused check from the checkout root.

```sh
uv run --locked pytest -q -s packages/lens-workspace/tests/test_labelled_corpus.py
```

The labels in [labels.tsv](labels.tsv) were assigned from the source calls and ROS API used at each site. Each row specifies the file, entity kind, unique source anchor, and expected name. A leading `?` marks an expression whose value depends on runtime inputs or is unresolved statically. The evaluator requires the package-relative path, exact line and byte column, kind and name or dynamic expression to agree. It counts extra predictions as false positives and missed labels as false negatives, then prints precision and recall for each entity kind.

The samples include aliases and constants, a lifecycle node, dynamic inputs and parameter overrides, sensor and configured QoS, callbacks and executors, service and action clients and servers, Python and C++ message filters, TF declarations and lookups, and C++ component registration. Both languages include a local class named `Subscriber` that should produce no ROS entity. QoS attributes and source ownership have separate focused tests.

The 17 measured kinds have between one and 14 labels each. The corpus does not estimate performance on unfamiliar repositories. It does not cover cross-file symbols, launch remapping, C++ preprocessor expansion and every message-filter construction form, generated parameter-library call sites, or complete type and QoS inference. Dynamic labels deliberately preserve the expression. Workspace-to-live matching and colcon builds have separate criteria.
