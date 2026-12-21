#include <memory>

#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/string.hpp"

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  auto node = std::make_shared<rclcpp::Node>("fixture_unmatched_subscriber");
  auto subscription = node->create_subscription<std_msgs::msg::String>(
      "/fixture_missing", 10, [](std_msgs::msg::String::ConstSharedPtr) {});
  rclcpp::spin(node);
  rclcpp::shutdown();
}
