#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <std_srvs/srv/trigger.hpp>

using Trigger = std_srvs::srv::Trigger;

void configure() {
  auto node = std::make_shared<rclcpp::Node>("power_service");
  auto monitor = node->create_client<Trigger>("/battery/status");
  auto reset = node->create_service<Trigger>(
      "/battery/reset",
      [](std::shared_ptr<Trigger::Request>, std::shared_ptr<Trigger::Response> out) {
        out->success = true;
      });
}
