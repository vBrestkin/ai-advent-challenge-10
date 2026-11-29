from pytest_bdd import given, scenarios, then, when

from record import scene_bounds, timestamp

scenarios("recording.feature")


@given("two sections of different lengths", target_fixture="lengths")
def lengths():
    return [24, 18]


@when("the video timeline is calculated", target_fixture="bounds")
def bounds(lengths):
    return scene_bounds(lengths)


@then("the second section starts on the first available frame after the first")
def check(bounds):
    assert bounds == [(0, 24), (24, 42)]
    assert timestamp(bounds[1][0], fps=12) == "00:00:02.000"
    assert timestamp(bounds[1][1], fps=12) == "00:00:03.500"
