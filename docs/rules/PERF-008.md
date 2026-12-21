# PERF-008 · Observer paused topic sampling

RosLens moves a sampled topic to on-demand mode when its own CPU, resident memory or incoming bandwidth exceeds the observer budget. The graph can still show the topic and its endpoints. Rate, bandwidth and latency require receiving messages.

The finding uses the observer's recorded demotion for that topic. Current resource values may be lower after sampling stops. Review the observer's load before re-enabling the topic.

[Observer collection limits](../../packages/lens-agent/README.md#collection-limits)
