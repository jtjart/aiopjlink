import asyncio
import sys
import unittest

# Allow the loop to close cleanly on Windows: run the tests on the selector loop instead of the default Proactor loop.
if sys.platform == "win32":
    if sys.version_info >= (3, 13):
        # Python 3.14 deprecates event loop policies (they are removed in 3.16). The test classes are all
        # `IsolatedAsyncioTestCase`s, and since 3.13 those take the loop to run on from `loop_factory`.
        # Pyright reads typeshed's `Callable` class attribute as a method it cannot bind a class to; the loop
        # class itself is what `loop_factory` is documented to take.
        unittest.IsolatedAsyncioTestCase.loop_factory = asyncio.SelectorEventLoop  # pyright: ignore[reportAttributeAccessIssue]
    else:
        # Before 3.13 `loop_factory` does not exist. The policy is deprecated only from 3.14, but typeshed marks
        # it as deprecated for every version.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # pyright: ignore[reportDeprecated]
