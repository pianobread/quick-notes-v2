"""Teach the small highlight model from the user's own notes (Qt-free).

    teachers.py    a strong teacher proposes highlights (rules, a model folder, a local LLM)
    proposals.py   one proposal = one stretch of a block, its label and its second guess
    dataset.py     the user's decisions, saved as an append-only file, and the examples built from it
    fitting.py     fit a candidate head from the examples
    evaluation.py  score the candidate and the installed model on held-out notes, decide
    registry.py    store candidates, switch the active model, roll back

Everything here works on plain data. The dialog (``ui/training_dialog.py``) only moves it
between threads and widgets. Nothing in this package changes a note.
"""
