Feature: Settings for individual daily projects
  Scenario: A day uses its own API key and the weekly budget
    Given the original, weekly and daily dotenv files
    When two daily projects load their settings
    Then each uses the applicable key and the same budget
