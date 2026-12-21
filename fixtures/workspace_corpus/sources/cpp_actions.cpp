#include <example_interfaces/action/fibonacci.hpp>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <rclcpp_action/rclcpp_action.hpp>

using Sequence = example_interfaces::action::Fibonacci;
using GoalHandle = rclcpp_action::ServerGoalHandle<Sequence>;

void connect() {
  auto node = std::make_shared<rclcpp::Node>("sequence");
  auto client = rclcpp_action::create_client<Sequence>(node, "/remote_sequence");
  auto server = rclcpp_action::create_server<Sequence>(
      node, "/local_sequence",
      [](const rclcpp_action::GoalUUID &, std::shared_ptr<const Sequence::Goal>) {
        return rclcpp_action::GoalResponse::REJECT;
      },
      [](const std::shared_ptr<GoalHandle>) {
        return rclcpp_action::CancelResponse::REJECT;
      },
      [](const std::shared_ptr<GoalHandle>) {});
}
