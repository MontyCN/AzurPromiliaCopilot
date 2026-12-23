"""
Where the recipes of the production panels stand (`config/<config name>.recipes.json`). The order of a list changes only
when a recipe is added: a place read once serves every later visit, the card tells if the tap hit.
"""
from module.base.button import ClickButton
from module.base.lang import game_lang
from module.base.server_day import server_day
from module.config.config_file import ConfigFile


class RecipeRecord:
    def __init__(self, file, readonly=False):
        """
        Args:
            file (ConfigFile):
            readonly (bool): Keep it for this run only, the template config has no file
        """
        self.file = file
        self.readonly = readonly
        data = file.load() if not readonly and file.exists() else {}
        # '<lang>:<building id>:<tab>' -> {'cells': [...], 'whole': the game day the list was read to its end}
        self.lists = data.get('lists') or {}

    @classmethod
    def for_config(cls, config):
        return cls(ConfigFile(config, 'recipes'), readonly=bool(getattr(config, 'is_template_config', False)))

    @staticmethod
    def key(building_id, tab):
        return f'{game_lang()}:{building_id}:{tab}'

    def cells(self, key):
        """
        Returns:
            list[tuple]: Cells as of ProductionPanel._panel_read_cells(), y from the start of the list
        """
        return [(text, ClickButton(tuple(area), name=name), cx, y, left, right)
                for text, name, area, cx, y, left, right in self.lists.get(key, {}).get('cells', [])]

    def is_whole(self, key):
        """
        Returns:
            bool: If the list was read to its end today: what is not in it is not on the panel
        """
        return self.lists.get(key, {}).get('whole') == server_day()

    def update(self, key, cells, whole=False):
        """
        Args:
            key (str):
            cells (list[tuple]): Every cell known of the list, [] to forget it
            whole (bool): The list was read from its start to its end
        """
        old = self.lists.get(key, {})
        new = {
            'cells': [[text, button.name, [int(v) for v in button.area], int(cx), int(y), int(left), int(right)]
                      for text, button, cx, y, left, right in cells],
            'whole': server_day() if whole else old.get('whole', '') if cells else '',
        }
        if new == old:
            return
        self.lists[key] = new
        if not self.readonly:
            self.file.save({'lists': self.lists})
