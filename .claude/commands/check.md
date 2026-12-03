---
description: Run the tests and the screenshot UI check, then report problems
---
1. Run `make test`. If anything fails, find the cause and fix it (code, not the test, unless the test is wrong).
2. Run `make ui-check`. Open every PNG in `build/shots/` and look for visual problems: clipped text,
   misaligned header/grid columns, unreadable colours (check the dark-theme shot too), missing widgets.
3. Summarise: tests passed/failed, what you fixed, anything that still looks wrong.
