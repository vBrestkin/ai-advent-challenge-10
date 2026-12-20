Feature: Evidence for operating the workshop assistant

  Scenario: A tool sequence records user request cost and provider attempts separately
    Given an isolated monitored service with a scripted provider
    When an assistant finds a profession and opens the trial with two tools
    Then the summary connects two tools and three provider calls without retries
    And it reports billed and estimated costs without user content
    And the exported metrics survive a process restart

  Scenario: A deliberately interrupted trial is scoped to synthetic traffic
    Given an isolated monitored service with a scripted provider
    When a synthetic trial is opened once successfully and once with an injected failure
    Then the summary isolates the failed trial from the successful search and model calls
    And production metrics contain no canary requests

  Scenario: A provider timeout is also visible from the recommendation route
    Given an isolated monitored service with a scripted provider
    When the model times out responding to a recommendation
    Then the inquiry records one failed model attempt with unknown cost

  Scenario: A synthetic trial must actually run the instrument it probes
    Given an isolated monitored service with a scripted provider
    When the model answers a synthetic query without calling tools
    Then the probe exposes an incomplete run

  Scenario: A telemetry outage preserves the public assistant response
    Given an isolated monitored service with a scripted provider
    When the monitoring database location becomes unavailable
    Then the assistant still answers and the failure is logged without user content
