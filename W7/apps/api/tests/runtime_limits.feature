Feature: Durable and bounded AI runtime protections

  Scenario: Runtime controls are opt-in and read validated environment
    Given default runtime environment
    Then runtime protections are disabled
    When runtime protections are enabled with a custom quota
    Then the custom quota is loaded
    And invalid or contradictory configuration is rejected

  Scenario: A visitor has an isolated quota with a timed reset
    Given a runtime with a quota of two per minute
    When one visitor sends three requests and the clock passes its window
    Then exactly two requests are admitted before the window resets
    And quota is independent across visitors and scopes

  Scenario: Concurrent admissions share the persisted visitor quota
    Given a runtime with a quota of two per minute
    When eight requests race for two admissions
    Then only two admissions succeed even after reopening the database

  Scenario: The budget reserves before each paid attempt and settles actual usage
    Given a runtime with one rouble daily and six tenths per attempt
    When a paid attempt settles for two tenths
    Then a second attempt can start and an overlapping reservation is declined
    And the provider price limit is numeric

  Scenario: Unknown costs remain reserved through a timeout and retry
    Given a runtime with one rouble daily and five tenths per attempt
    When a paid attempt times out and its retry reports tokens without a price
    Then the timeout and retry are recorded and another paid attempt is declined
    And a local attempt still works

  Scenario: Concurrent attempts contend for the same daily budget
    Given a runtime with one rouble daily and six tenths per attempt
    When eight paid attempts compete for the daily budget
    Then only one paid attempt starts and the unknown charge survives reopening

  Scenario: A reservation settles against the UTC day when it was made
    Given a runtime with one rouble daily and one rouble per attempt
    When an attempt starts before UTC midnight and settles after UTC midnight
    Then its settlement does not replenish the new day's budget

  Scenario: Queue cancellation and full-queue rejection preserve availability
    Given a runtime with one working slot and one waiting slot
    When a caller queues behind a running request and is cancelled
    Then a full queue rejected a third request and a replacement can start after release

  Scenario: A queue timeout frees capacity
    Given a runtime with one working slot and a short queue deadline
    When a request waits too long for a slot
    Then the expired request is rejected and the slot remains usable

  Scenario: A provider charge above the bound is recorded in full
    Given a runtime with eighty kopecks daily and forty kopecks per attempt
    When the provider reports a forty-five kopeck charge
    Then the next forty kopeck reservation is declined
