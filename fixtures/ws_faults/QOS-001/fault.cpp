#include <chrono>
#include <memory>

#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/string.hpp"

int main(int argc, char **argv) {
  using namespace std::chrono_literals;
  rclcpp::init(argc, argv);

  auto publisher_node = std::make_shared<rclcpp::Node>("fixture_qos_publisher");
  auto subscriber_node = std::make_shared<rclcpp::Node>("fixture_qos_subscriber");
  auto publisher = publisher_node->create_publisher<std_msgs::msg::String>(
      "/fixture_qos", rclcpp::QoS(10).best_effort());
  auto subscriber = subscriber_node->create_subscription<std_msgs::msg::String>(
      "/fixture_qos", rclcpp::QoS(10).reliable(),
      [](std_msgs::msg::String::ConstSharedPtr) {});
  auto timer = publisher_node->create_wall_timer(100ms, [publisher]() {
    std_msgs::msg::String message;
    message.data = "fixture";
    publisher->publish(message);
  });

  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(publisher_node);
  executor.add_node(subscriber_node);
  executor.spin();
  rclcpp::shutdown();
}
