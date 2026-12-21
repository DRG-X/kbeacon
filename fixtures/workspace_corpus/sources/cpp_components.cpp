#include <rclcpp/rclcpp.hpp>
#include <rclcpp_components/register_node_macro.hpp>
#include <std_msgs/msg/string.hpp>

namespace demo {
class Relay : public rclcpp::Node {
 public:
  explicit Relay(const rclcpp::NodeOptions &options)
      : rclcpp::Node("relay", options) {
    output_ = create_publisher<std_msgs::msg::String>(
        "/relayed", rclcpp::QoS(2).transient_local());
  }

 private:
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr output_;
};
}  // namespace demo

RCLCPP_COMPONENTS_REGISTER_NODE(demo::Relay);
