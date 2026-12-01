"""Run against a built wheel outside the source checkout: python -I wheel_check.py WHEEL."""
from pathlib import Path
import importlib
import sys
import tempfile
import zipfile


def check(wheel):
    modules = ('remarkable_to_obsidian', 'bound_tasks', 'checkbox_copy', 'import_history',
               'native_checkbox_binding', 'native_checkbox_mapping', 'native_task_import',
               'source_native_tick', 'task_application', 'task_publication', 'reviewed_native')
    with tempfile.TemporaryDirectory() as directory:
        installed = Path(directory)
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(installed)
        sys.path.insert(0, str(installed))
        # -I removes cwd/PYTHONPATH; dependency environment remains available.
        for name in modules:
            module = importlib.import_module(name)
            assert Path(module.__file__).resolve().is_relative_to(installed), name
        from bound_tasks import BindingError, complete_bound_tasks
        from remarkable_to_obsidian import _inject_tasks
        from native_checkbox_mapping import Refused
        from task_publication import validate_snapshot
        text = '- [ ] keep exact wording <!--synthetic-bound-->\n- [x] already complete\n'
        expected = text.replace('[ ]', '[x]', 1)
        assert _inject_tasks(text, [], bound_completions={'<!--synthetic-bound-->': True}) == expected
        assert complete_bound_tasks(expected, {'<!--synthetic-bound-->': False}) == expected
        try:
            complete_bound_tasks(text, {'<!--synthetic-bound-->': True, '<!--missing-->': True})
        except BindingError:
            pass
        else:
            raise AssertionError('missing identity accepted')
        try:
            validate_snapshot({'members': {}})
        except Refused:
            pass
        else:
            raise AssertionError('incomplete native snapshot accepted')
        print('11 installed runtime modules; bound completion, no untick, missing identity and incomplete snapshot refusals passed')


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve())
