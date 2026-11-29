Feature: Shared ruble budget
  Scenario: Unknown charges remain reserved across restarts
    Given an empty two-ruble budget
    When a known and an unknown charge are recorded
    Then the second process sees the reservation and cannot overspend
