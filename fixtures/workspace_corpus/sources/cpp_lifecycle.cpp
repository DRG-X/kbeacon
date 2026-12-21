#include <geometry_msgs/msg/twist.hpp>
#include <rclcpp_lifecycle/lifecycle_node.hpp>
#include <rclcpp/rclcpp.hpp>

class DriveState : public rclcpp_lifecycle::LifecycleNode {
 public:
  DriveState() : rclcpp_lifecycle::LifecycleNode("drive_state") {
    input_ = create_subscription<geometry_msgs::msg::Twist>(
        "/drive/" "cmd", rclcpp::QoS(4).best_effort(),
        [](geometry_msgs::msg::Twist::ConstSharedPtr) {});
    declare_parameter<double>("track_width", 0.45);
  }

 private:
  rclcpp::Subscription<geometry_msgs::msg::Twist>::SharedPtr input_;
};
