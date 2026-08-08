from aiogram.fsm.state import State, StatesGroup


class BroadcastStates(StatesGroup):
    mode = State()  # forward or copy
    audience = State()  # all / active / book
    confirm = State()  # last chance before 50k messages go out
