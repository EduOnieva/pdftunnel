from pdftunnel.panel.limiter import SignInLimit


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_five_wrong_tries_and_the_address_waits():
    clock = Clock()
    limit = SignInLimit(clock=clock)
    for _ in range(4):
        limit.failed("203.0.113.5")
        assert limit.wait_seconds("203.0.113.5") == 0
    clock.now += 60
    limit.failed("203.0.113.5")
    assert limit.wait_seconds("203.0.113.5") == 15 * 60 - 60  # until the first one is 15 min old
    assert limit.wait_seconds("198.51.100.9") == 0  # another address is not held up
    clock.now += 15 * 60 - 61
    assert limit.wait_seconds("203.0.113.5") == 1
    clock.now += 1
    assert limit.wait_seconds("203.0.113.5") == 0


def test_tries_older_than_the_window_do_not_count():
    clock = Clock()
    limit = SignInLimit(clock=clock)
    for _ in range(4):
        limit.failed("a")
    clock.now += 15 * 60
    limit.failed("a")
    assert limit.wait_seconds("a") == 0


def test_a_sign_in_forgets_the_wrong_tries():
    limit = SignInLimit(clock=Clock())
    for _ in range(4):
        limit.failed("a")
    limit.succeeded("a")
    limit.succeeded("never seen")
    limit.failed("a")
    assert limit.wait_seconds("a") == 0


def test_a_stranger_cannot_fill_the_memory_with_addresses():
    clock = Clock()
    limit = SignInLimit(clock=clock, max_addresses=100)
    for _ in range(5):
        limit.failed("blocked")
    for number in range(500):
        limit.failed(f"address-{number}")
    assert len(limit._failures) == 100
    clock.now += 15 * 60
    assert limit.wait_seconds("address-499") == 0 and "address-499" not in limit._failures
