"""Which action item of a meeting is which task of its new summary. An item keeps its tick and what the person
changed, so these must not go to another task. Where nothing tells which task an item is, one that the person
has touched is none of them, and stays in the list as it was."""

from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property

from meetingnotes.core.action_items import may_be_same

# What it says that two have the same person or label, names that can be the same person's, and the same day,
# line or place. A name says more than the other three together, so a tick stays with someone it was for. Of
# a task they have alone and one they share, the other three can tell which it is, unless both were there and
# still are: then a name in common says less than any of them.
_SAME_NAME, _SHARED_NAME, _SAME_DETAIL, _OTHER_OF_BOTH = 8, 7, 2, 1
# Of more tasks with the same words than this, only those that are quite the same are found again.
MAX_COMPARED = 100


@dataclass(frozen=True)
class Said:
    """What an item or a task says, as far as it is compared; what it does not say is empty. `first_part` is
    the task up to its first dash, and `owner` only what the line itself has: the label over it can be a
    person too. `maybe_owner` is the end of the task when it can be the owner instead, and `short` the task
    without it. `people` are those it is for: a sure owner, or else the label when it is someone the app
    knows, `maybe_owner` or an owner that is not sure, and the one that was set by hand. `bare` is the task
    without "the" and "a", and `its` those left out that can also be "it". The person took one that is
    `deleted` off the list, but its line can still be a task of the summary."""

    read_from: str | None
    line: str
    task: str
    first_part: str
    owner: str
    label: str
    due: str
    people: frozenset[str] = frozenset()
    short: str = ""
    maybe_owner: str = ""
    bare: str = ""
    its: frozenset[str] = frozenset()
    done: bool = False
    edited: bool = False
    in_summary: bool = True
    deleted: bool = False

    @property
    def who(self) -> str:
        return self.owner or self.label

    @property
    def is_touched(self) -> bool:
        return self.done or self.edited


# Two that have one of these in common say the same.
_THE_SAME: tuple[Callable[[Said], Hashable], ...] = (
    lambda said: said.read_from,
    lambda said: (said.task, said.label, said.owner, said.due),
)


def pairs(items: Sequence[Said], tasks: Sequence[Said]) -> list[int | None]:
    """For each task of the summary the place in `items` of the one that has it already, if any."""
    matching = _Matching(items, tasks)
    for part in _THE_SAME:
        matching.pair_same(part)
    matching.pair_without_articles()
    matching.pair_alike()
    matching.pair_alike(also_gone=True)
    matching.pair_alike(in_short=True)
    return matching.found


class _Matching:
    def __init__(self, items: Sequence[Said], tasks: Sequence[Said]) -> None:
        self.items = items
        self.tasks = tasks
        self.found: list[int | None] = [None] * len(tasks)
        self.left = set(range(len(items)))
        # The items that could be several tasks, and these tasks.
        self.unclear: set[int] = set()
        self.contested: set[int] = set()
        # The items that were like the task of someone who has an item of their own. They can only be a task
        # of their own person now.
        self.waiting: set[int] = set()
        # One that was gone from the summary counts as there when no other has its words.
        listed = {item.first_part for item in items if item.in_summary}
        self.listed = {i for i, item in enumerate(items) if item.in_summary or item.first_part not in listed}
        self.with_words = Counter(items[i].short for i in self.listed)
        self.stood = self._stayed()

    def pair_same(self, part: Callable[[Said], Hashable]) -> None:
        """Pair those that have this part in common."""
        same: defaultdict[Hashable, tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
        for i in sorted(self.left):
            same[part(self.items[i])][0].append(i)
        for t in self._free_tasks():
            same[part(self.tasks[t])][1].append(t)
        stayed = self._stayed()
        for mine, new in same.values():
            mine = self._without_spare(mine, new)
            if len(mine) != len(new):
                of_mine = set(mine)
                for t in new:
                    if stayed.get(t) in of_mine:
                        self._pair([stayed[t]], [t])
                mine = [i for i in mine if i in self.left]
                new = [t for t in new if self.found[t] is None]
            self._pair_any(mine, new)

    def pair_alike(self, also_gone: bool = False, in_short: bool = False) -> None:
        """Pair those with the same words, the ones that have the most else in common first. One that was
        gone while others with its words were there needs a name in common, or the line when only one of the
        two names someone. With in_short, "Testing - de Vries" has the words of "Testing", as nobody knows
        whether "de Vries" is a person, but not those of "Testing - the website"."""
        with_words: defaultdict[str, set[int]] = defaultdict(set)
        for i in self.left if also_gone else self.left & self.listed:
            item = self.items[i]
            for words in (item.short,) if in_short else (item.task, item.line or item.task):
                with_words[words].add(i)
        stayed = self._stayed()
        alike: defaultdict[int, list[tuple[int, int]]] = defaultdict(list)
        names_now = {(self.tasks[t].short, self.tasks[t].who) for t in self._free_tasks()}
        for t in self._free_tasks():
            task = self.tasks[t]
            words = (task.short,) if in_short else (task.task, task.line)
            same = set().union(*(with_words.get(said, ()) for said in words))
            if len(same) <= MAX_COMPARED:
                names_before = {self.items[i].who for i in same}
                for i in same:
                    item = self.items[i]
                    if in_short and item.maybe_owner and task.maybe_owner:
                        # Two topics, or one owner in other words: with this doubt it is no third task.
                        self.unclear.add(i)
                        continue
                    # "Kari og Ola" is not the task of "Kari" when both were there and still are.
                    both_stay = task.who in names_before and (task.short, item.who) in names_now
                    names = _names_in_common(item, task, _OTHER_OF_BOTH if both_stay else _SHARED_NAME)
                    is_line = item.line == task.line != ""
                    is_another = bool(item.who and task.who) or not is_line
                    if i not in self.listed and not names and is_another:
                        continue
                    details = (item.due == task.due != "") + is_line + (stayed.get(t) == i)
                    alike[names + _SAME_DETAIL * details].append((i, t))
        for likeness in sorted(alike, reverse=True):
            free = [(i, t) for i, t in alike[likeness] if i in self.left and self.found[t] is None]
            not_theirs = {pair for pair in free if self._has_its_own(*pair)}
            self.waiting |= {i for i, _ in not_theirs}
            for group in _groups([pair for pair in free if pair not in not_theirs]):
                group = self._others_first(group)
                of_mine, new = sorted({i for i, _ in group}), sorted({t for _, t in group})
                is_any = len(group) == len(of_mine) * len(new)
                if len(of_mine) == len(new) and (only := _only_way(group)):
                    is_any = True
                    group = only
                    of_mine, new = [i for i, _ in only], [t for _, t in only]
                is_any = is_any and not any(self._is_someone_elses(i, t) for i, t in group)
                self._pair_any(of_mine, new, is_any)

    def pair_without_articles(self) -> None:
        """Pair "Send the report" and "Send a report" when both are for the same person and day, and that
        person has it only once among those that are left, whatever the day. When only the day differs, it can
        be the same task too, so the item is not someone else's "Send the report"."""
        with_words: defaultdict[str, tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
        for i in self.left & self.listed:
            with_words[self.items[i].bare][0].append(i)
        for t in self._free_tasks():
            with_words[self.tasks[t].bare][1].append(t)
        for words, (mine, new) in with_words.items():
            if not words or max(len(mine), len(new)) > MAX_COMPARED:
                continue
            of_one = [(i, t) for i in mine for t in new if _is_same_person(self.items[i], self.tasks[t])]
            of_one = [pair for group in _groups(of_one) for pair in self._others_first(group)]
            of_item, of_task = Counter(i for i, _ in of_one), Counter(t for _, t in of_one)
            for i, t in of_one:
                item, task = self.items[i], self.tasks[t]
                is_same = item.due == task.due and (item.its <= task.its or task.its <= item.its)
                if is_same and of_item[i] == of_task[t] == 1:
                    self._pair([i], [t])
            in_same_words = {i for i, t in of_one if self.items[i].task == self.tasks[t].task}
            self.unclear |= {i for i in of_item if self.items[i].who and i not in in_same_words}

    @cached_property
    def own(self) -> dict[int, set[int]]:
        """For each task the items with its words that are for one of its people, also when they were gone."""
        with_words: defaultdict[str, list[int]] = defaultdict(list)
        for i, item in enumerate(self.items):
            with_words[item.short].append(i)
        return {
            t: {i for i in same if _share_people(self.items[i], task)}
            for t, task in enumerate(self.tasks)
            if task.people and len(same := with_words[task.short]) <= MAX_COMPARED
        }

    def _has_its_own(self, i: int, t: int) -> bool:
        """Whether the task is someone's who has an item of their own for it that is left, and this is another
        one that is touched: then it is not the same task with a corrected owner."""
        if not self.items[i].is_touched or i in (own := self.own.get(t, set())):
            return False
        return not own.isdisjoint(self.left)

    def _is_someone_elses(self, i: int, t: int) -> bool:
        """Whether a touched item is one person's and the task another's. It can be the same task with a
        corrected owner when no other item in the summary had its words, or when the task stands where the
        item stood."""
        item, task = self.items[i], self.tasks[t]
        is_only_one = i in self.listed and self.with_words[item.short] == 1
        if not item.is_touched or is_only_one or self.stood.get(t) == i:
            return False
        # "Testing - de Vries" gets another person only from the label over it.
        is_same_line = item.line == task.line != "" and not (item.label and task.label)
        return bool(item.people and task.people) and not is_same_line and not _share_people(item, task)

    def _pair_any(self, mine: list[int], new: list[int], is_any: bool = True) -> None:
        """Pair these in their order, as far as nothing that the person touched can go to another task.
        `is_any` is false when not each of the items is as much like each of the tasks."""
        mine = self._without_spare(mine, new)
        if not (is_any and self._is_either(mine, new)):
            touched = {i for i in mine if self.items[i].is_touched}
            mine = [i for i in mine if i not in touched]
            if touched and new:
                self.unclear |= touched
                self.contested.update(new)
        self._pair(mine, new)

    def _is_either(self, mine: list[int], new: list[int]) -> bool:
        """Whether it makes no difference which of these items is which of the tasks."""
        if any(i in self.unclear and not self.items[i].deleted for i in mine):
            return False
        if any(i not in self.own.get(t, ()) for i in self.waiting.intersection(mine) for t in new):
            return False
        if not self.contested.isdisjoint(new):
            return False
        if len(mine) > len(new):
            return all(self.items[i].done and not self.items[i].edited for i in mine)
        return len(mine) == len(new) or len({self.tasks[t].read_from for t in new}) == 1

    def _without_spare(self, mine: list[int], new: list[int]) -> list[int]:
        """These items without the deleted ones that no task is left for, when the others get theirs first."""
        deleted = [i for i in mine if self.items[i].deleted]
        spare = set(deleted[max(0, len(new) - (len(mine) - len(deleted))) :])
        return [i for i in mine if i not in spare]

    def _others_first(self, group: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """These pairs of an item and a task, without a deleted item for a task that another one can be, when
        there are enough others."""
        others = [(i, t) for i, t in group if not self.items[i].deleted]
        tasks = {t for _, t in others}
        if len({i for i, _ in others}) < len({t for _, t in group}):
            return group
        return [(i, t) for i, t in group if not self.items[i].deleted or t not in tasks]

    def _pair(self, mine: list[int], new: list[int]) -> None:
        for i, t in zip(mine, new, strict=False):
            self.found[t] = i
            self.left.remove(i)

    def _free_tasks(self) -> list[int]:
        return [t for t, i in enumerate(self.found) if i is None]

    def _stayed(self) -> dict[int, int]:
        """For each task that is left the item that stood in its place among those that start with the same
        words, when there are as many of them as before."""
        before, now = (defaultdict(list) for _ in range(2))
        for i in sorted(self.left & self.listed):
            before[self.items[i].first_part].append(i)
        for t in self._free_tasks():
            now[self.tasks[t].first_part].append(t)
        return {
            t: i
            for words, places in now.items()
            if len(before[words]) == len(places)
            for t, i in zip(places, before[words], strict=True)
        }


def _names_in_common(item: Said, task: Said, shared: int) -> int:
    """How much the two have in common in who they are for and in the label over them. `shared` is what
    it says when who they are for is not the same, but can be, or is one of several."""

    def alike(name: str, other: str, shared: int = _SHARED_NAME) -> int:
        if not name or not other:
            return 0
        return _SAME_NAME if name == other else shared if may_be_same(name, other) else 0

    # Without an owner in one of the lines the two are only the labels.
    if not item.owner and not task.owner:
        return alike(item.label, task.label, shared)
    return alike(item.who, task.who, shared) + alike(item.label, task.label)


def _share_people(item: Said, task: Said) -> bool:
    return any(may_be_same(name, other) for name in item.people for other in task.people)


def _is_same_person(item: Said, task: Said) -> bool:
    """Whether the two are for the same person or topic, or neither says who it is for."""
    return _share_people(item, task) if item.people and task.people else item.who == task.who


def _groups(alike: list[tuple[int, int]]) -> Iterator[list[tuple[int, int]]]:
    """The pairs of an item and a task, those that share one of the two together."""
    of_item, of_task = defaultdict(list), defaultdict(list)
    for i, t in alike:
        of_item[i].append(t)
        of_task[t].append(i)
    while of_item:
        group: list[tuple[int, int]] = []
        waiting = [next(iter(of_item))]
        while waiting:
            i = waiting.pop()
            for t in of_item.pop(i, []):
                group.append((i, t))
                waiting += of_task.pop(t, [])
        yield group


def _only_way(group: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """These pairs with each item and each task once, when that can be done in one way only."""
    many = len({i for i, _ in group})
    found: list[tuple[int, int]] = []
    while group:
        of_item, of_task = Counter(i for i, _ in group), Counter(t for _, t in group)
        last = next(((i, t) for i, t in group if of_item[i] == 1 or of_task[t] == 1), None)
        if last is None:
            return []
        found.append(last)
        group = [(i, t) for i, t in group if i != last[0] and t != last[1]]
    return found if len(found) == many else []
