# TIME-005 · Host clock skew versus stable header delay

Status is missing in passive diagnosis. Two topics carry headers consistently 200 ms behind observer time. Neither the per-topic header sample nor the endpoint graph establishes a remote host identity or the time spent between header stamping and arrival.

Correlate authenticated publisher-to-host membership with independently measured clock quality or offset. Confirm the clock type, sample multiple topics over a window and separate unknown or simulated clocks. Preserve the measured header offset as evidence without treating it as host clock skew on its own.

Check synchronization on both hosts with chronyc tracking or timedatectl timesync-status and inspect where the driver stamps the data. Restore clock synchronization after confirming an independent clock offset. [Paired fixture](../../fixtures/ws_faults/TIME-005/) · [Reference 1](https://github.com/ros2/rmw/blob/8cb94a87cf3f4049abe2d563af893517bf336930/rmw/include/rmw/topic_endpoint_info.h#L29-L47) · [Reference 2](https://github.com/ros2/rmw/blob/8cb94a87cf3f4049abe2d563af893517bf336930/rmw/include/rmw/types.h#L633-L715) · [Reference 3](https://chrony-project.org/doc/4.6/chronyc.html)
