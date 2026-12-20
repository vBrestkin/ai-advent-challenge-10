Feature: Private Day 34 measurement requests

  Scenario: The optimized fixture caches only within the current benchmark run
    Given an isolated benchmark endpoint with a model fixture
    When two visitors repeat a public FAQ and then it is requested in a new run
    Then the cache is cold then warm and cold again
    And the measurements are isolated from production without writing a session database

  Scenario: A controlled timeout recovers through the same agent
    Given an isolated benchmark endpoint with a model fixture
    When the trial loses its first model reply
    Then the trial succeeds after one measured retry without a paid call

  Scenario: A controlled persistent model outage cannot contact the live provider
    Given an isolated benchmark endpoint with no fixture for healthy requests
    When the trial provider is marked unavailable
    Then the visitor gets the local explanation and measured failed attempts

  Scenario: Paid benchmark requests honor the shared daily budget
    Given an isolated benchmark endpoint with a protected scripted paid provider
    When two different runs ask for two fresh public FAQs
    Then only one provider request is allowed and the second reports the budget limit

  Scenario: Arbitrary request content is rejected before a model invocation
    Given an isolated benchmark endpoint with no fixture for healthy requests
    When the client submits an unsupported scenario or a free-form question
    Then the endpoint rejects both requests without contacting the provider

  Scenario: Demonstrating exhausted limits leaves the live counters unchanged
    Given an isolated benchmark endpoint with a protected scripted paid provider
    When the canary fills the quota and the budget in isolated controls
    Then each limit returns a useful reply with zero attempts and the regular request still works

  Scenario: Provider mode can be checked without spending
    Given an isolated benchmark endpoint with a model fixture
    When I check the provider mode without posting measurements
    Then the endpoint reports the active fixture without contacting the model
