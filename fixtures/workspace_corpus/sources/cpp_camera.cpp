#include <chrono>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/image.hpp>

constexpr auto kImageTopic = "/rear/image";

class RearCamera : public rclcpp::Node {
 public:
  RearCamera() : rclcpp::Node("rear_camera") {
    publisher_ = this->create_publisher<sensor_msgs::msg::Image>(
        kImageTopic, rclcpp::SensorDataQoS());
    heartbeat_ = create_wall_timer(std::chrono::milliseconds(400), [] {});
  }

 private:
  rclcpp::Publisher<sensor_msgs::msg::Image>::SharedPtr publisher_;
  rclcpp::TimerBase::SharedPtr heartbeat_;
};
