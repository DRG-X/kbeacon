#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/string.hpp>

void observe() {
  auto node = std::make_shared<rclcpp::Node>("concurrent_observer");
  auto group = node->create_callback_group(rclcpp::CallbackGroupType::Reentrant);
  rclcpp::SubscriptionOptions options;
  options.callback_group = group;
  auto sink = node->create_subscription<std_msgs::msg::String>(
      "/events", rclcpp::QoS(20), [](std_msgs::msg::String::ConstSharedPtr) {}, options);
  rclcpp::executors::MultiThreadedExecutor executor;
  executor.add_node(node);
}
