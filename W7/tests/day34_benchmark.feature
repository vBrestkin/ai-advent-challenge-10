# language: en
Feature: Bounded Day 34 benchmark

  Scenario: Both variants receive the same clean workload and the report measures cost
    Given a scripted observation endpoint
    When I benchmark the clean workload
    Then the two variants receive identical ordered cases with balanced repetition
    And the report splits verified answers, cost, and unknown billing

  Scenario: Two requests can be in flight without exceeding the configured bound
    Given a scripted observation endpoint that waits for two simultaneous requests
    When I benchmark the clean workload with two parallel slots
    Then the benchmark has exactly two requests in flight at its peak

  Scenario: Failure and recovery have their own report
    Given a scripted observation endpoint
    When I benchmark one controlled outage and recovery
    Then only the optimized variant is measured and recovery follows the outage

  Scenario: Invalid parameter values prevent requests
    Given a scripted observation endpoint
    When I ask for a run above the configured bounds
    Then the benchmark rejects the configuration before it contacts the endpoint

  Scenario: Missing model measurements are not treated as zero
    Given a scripted observation endpoint with missing billing measurements
    When I benchmark the clean workload
    Then the report labels malformed responses and excludes their measurements

  Scenario: An interrupted connection is recorded without rerunning the request
    Given a scripted observation endpoint with one connection failure
    When I benchmark the clean workload
    Then the report records the failed request without counting any model calls for it

  Scenario: The benchmark targets only its local private endpoint
    Given a local HTTP connection stub
    When I send one benchmark observation
    Then the request uses the fixed private loopback endpoint

  Scenario: A fixture comparison cannot be reported as live provider data
    Given a scripted observation endpoint
    When I request a live comparison but observe the fixture
    Then fixture responses are identified and rejected as live observations

  Scenario: Misconfiguration is detected before contacting the provider
    Given the private loopback service reports fixture mode
    When I ask the CLI to send live benchmark requests
    Then the CLI refuses the mode mismatch before posting

  Scenario: Fault injection is independently identified in a live recovery check
    When I request a live recovery measurement with a controlled outage
    Then the outage uses the fixture and the healthy check is labeled live
