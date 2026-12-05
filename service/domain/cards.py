"""Compatibility names for the card-batch (paging) module.

The behaviour lives in :mod:`service.domain.paging`; this alias lets callers
import `issue`, `confirm`, `resume` and `read` under a card-oriented name.
"""

from . import paging as _paging

issue = _paging.issue
issue_cards = _paging.issue
open_batch = _paging.issue
confirm = _paging.confirm
receive = _paging.confirm
receive_cards = _paging.confirm
acknowledge = _paging.confirm
resume = _paging.resume
resume_cards = _paging.resume
read = _paging.read
read_batch = _paging.read
read_cards = _paging.read
configure = _paging.configure
MAX_LIST = _paging.MAX_LIST
MAX_LIMIT = _paging.MAX_LIMIT
