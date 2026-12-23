"""
Every task that fights builds on the classes of tasks/combat and replaces some of their methods. A call in the fight
that gets a new argument breaks off each fight of a task whose method does not take it, and no test of that task may run
the loop: 12-23, `read` of combat_progress_update() was missing in 日渡尘影 and in the event with a simulation.
"""
import importlib
import inspect
import pkgutil
import sys

import tasks


def modules():
    """
    Returns:
        list[str]: Every module under tasks/, imported. One that does not import fails the test, its classes would not
            be looked at
    """
    names = [module.name for module in pkgutil.walk_packages(tasks.__path__, 'tasks.')]
    for name in names:
        importlib.import_module(name)
    return names


def subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from subclasses(sub)


def fight_classes():
    """
    Returns:
        set[type]: The classes defined in tasks/combat and all that build on one of them
    """
    base = {cls for name, module in list(sys.modules.items()) if name.startswith('tasks.combat.')
            for cls in vars(module).values() if inspect.isclass(cls) and cls.__module__.startswith('tasks.combat.')}
    out = base | {sub for cls in base for sub in subclasses(cls)}
    return {cls for cls in out if cls.__module__.startswith('tasks.')}


def not_taken(own, replaced):
    """
    Returns:
        list[str]: Arguments a call written for `replaced` can pass that `own` does not take, and those `own` needs that
            such a call does not pass
    """
    own, replaced = (inspect.signature(method).parameters for method in (own, replaced))
    kinds = {parameter.kind for parameter in own.values()}
    named = {name for name, parameter in replaced.items()
             if parameter.kind not in (parameter.VAR_KEYWORD, parameter.VAR_POSITIONAL)}
    out = [] if inspect.Parameter.VAR_KEYWORD in kinds else [name for name in replaced if name in named - set(own)]
    return out + [f'{name} (needed)' for name, parameter in own.items()
                  if name not in named and parameter.default is parameter.empty
                  and parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)]


def faults(classes):
    """
    Returns:
        list[str]: Overrides that do not take the arguments of the method they replace, that of a parent or of the next
            mixin of a class
    """
    out = set()
    for cls in classes:
        last = {}
        for owner in cls.__mro__:
            for name, method in vars(owner).items():
                method = getattr(method, '__func__', method)
                if not inspect.isfunction(method) or name.startswith('__'):
                    continue
                if name in last:
                    own_class, own = last[name]
                    if missing := not_taken(own, method):
                        out.add(f'{own_class.__module__}.{own_class.__name__}.{name} does not take {missing} of '
                                f'{owner.__module__}.{owner.__name__}')
                last[name] = owner, method
    return sorted(out)


def test_overrides_take_the_arguments():
    assert len(modules()) > 100
    classes = fight_classes()
    names = {cls.__name__ for cls in classes}
    assert {'Combat', 'CombatState', 'ApproachWalk', 'Abyss', 'Crisis', 'Dungeon'} <= names
    assert not faults(classes)


def test_a_fault_is_found():
    class Fight:
        def look(self, hud=True, read=True):
            pass

        def step(self):
            pass

    class Walk:
        def step(self, bearing):
            pass

    class Old(Fight):
        def look(self, hud=True):
            pass

    class Mixed(Walk, Fight):
        def look(self, *args, **kwargs):
            pass

    assert ['read' in fault and 'Old.look' in fault for fault in faults([Old])] == [True]
    # A mixin before the fight replaces its method too
    assert ['bearing (needed)' in fault and 'Walk.step' in fault for fault in faults([Mixed])] == [True]
