#include <message_filters/subscriber.h>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/laser_scan.hpp>

namespace monitor {
template<typename T>
struct Subscriber {
  explicit Subscriber(const char *) {}
};
}

void inspect(rclcpp::Node::SharedPtr node) {
  message_filters::Subscriber<sensor_msgs::msg::LaserScan> subscription(
      node.get(), "/scan", rmw_qos_profile_sensor_data);
  monitor::Subscriber<int> counter("local samples");
  auto selected = node->get_parameter("selected_source");
}
