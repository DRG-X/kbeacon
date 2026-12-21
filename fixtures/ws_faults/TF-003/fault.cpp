#include <chrono>
#include <memory>

#include "rclcpp/rclcpp.hpp"
#include "tf2_msgs/msg/tf_message.hpp"

int main(int argc, char **argv) {
  using namespace std::chrono_literals;
  rclcpp::init(argc, argv);
  auto node = std::make_shared<rclcpp::Node>("fixture_stale_broadcaster");
  auto publisher = node->create_publisher<tf2_msgs::msg::TFMessage>("/tf", 10);
  auto clock = node->get_clock();
  auto timer = node->create_wall_timer(100ms, [publisher, clock]() {
    tf2_msgs::msg::TFMessage message;
    auto &transform = message.transforms.emplace_back();
    transform.header.stamp = clock->now() - rclcpp::Duration(3, 0);
    transform.header.frame_id = "fixture_odom";
    transform.child_frame_id = "fixture_base";
    transform.transform.rotation.w = 1.0;
    publisher->publish(message);
  });
  rclcpp::spin(node);
  rclcpp::shutdown();
}
