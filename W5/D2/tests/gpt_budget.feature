Feature: One hard budget for multiple experiment processes
  Scenario: An unconfirmed request holds its reservation
    Given a budget of two rubles
    When two processes reserve a ruble each and one reports actual spending of twenty kopecks
    Then a further ruble is denied and the unresolved amount stays reserved
