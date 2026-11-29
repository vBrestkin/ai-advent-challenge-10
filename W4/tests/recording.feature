Feature: Silent screencast timing
  Scenario: Scene anchors match the encoded frame counts
    Given two sections of different lengths
    When the video timeline is calculated
    Then the second section starts on the first available frame after the first
