#include <cstdlib>
#include <iostream>

#include "scaffold_interfaces/action/collect_status.hpp"
#include "scaffold_interfaces/msg/status_sample.hpp"
#include "scaffold_interfaces/srv/get_status.hpp"

int main()
{
  scaffold_interfaces::msg::StatusSample sample;
  sample.stamp.sec = 42;
  sample.label = "fixture";
  sample.ready = true;

  scaffold_interfaces::srv::GetStatus::Request request;
  request.label = sample.label;
  scaffold_interfaces::srv::GetStatus::Response response;
  response.found = true;
  response.sample = sample;

  scaffold_interfaces::action::CollectStatus::Goal goal;
  goal.label = sample.label;
  goal.sample_count = 1;
  scaffold_interfaces::action::CollectStatus::Feedback feedback;
  feedback.latest = sample;
  scaffold_interfaces::action::CollectStatus::Result result;
  result.observed_count = goal.sample_count;

  if (request.label != "fixture" || !response.found || response.sample != sample ||
    goal.label != "fixture" || feedback.latest != sample || result.observed_count != 1)
  {
    return EXIT_FAILURE;
  }
  std::cout << "C++ constructed the installed message, service and action types.\n";
  return EXIT_SUCCESS;
}
