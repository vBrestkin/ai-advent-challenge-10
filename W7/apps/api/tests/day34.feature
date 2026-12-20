Feature: Workshop assistant under load and provider faults

  Scenario: Public FAQ is reused across sessions without their private state
    Given an assistant with Day 34 protections and a scripted model
    When two visitors ask the same public catalog question
    Then the cheap model is called once without tools
    And each visitor receives their own session and an empty plan

  Scenario: A timed out model call is repeated once
    Given an assistant with Day 34 protections and a scripted model
    When the provider times out before returning the public FAQ
    Then the assistant answers after one recorded repeat

  Scenario: A persistent provider failure keeps the public workshop available
    Given an assistant with Day 34 protections and a scripted model
    When the provider is unavailable for a trial request
    Then the visitor gets a clear local response without a plan change

  Scenario: The assistant and the legacy recommendations share the daily budget
    Given an assistant with a daily budget for a single paid attempt
    When a catalog response spends the available budget
    Then the legacy recommendation responds without another paid attempt

  Scenario: A server quota limits repeated paid requests from one session
    Given an assistant with a one-request session quota
    When one visitor sends two different public FAQ questions in their session
    Then the second question gets a useful quota message without a model call

  Scenario: Visitors behind the trusted edge have separate limits on the legacy API
    Given a legacy API behind the site proxy with a one-request quota
    When two client addresses use the legacy API and the first repeats
    Then each client gets one model call before the repeated request is limited
