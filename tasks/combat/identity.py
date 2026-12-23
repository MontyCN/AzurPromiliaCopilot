"""
Who is on the field: the skill button of the HUD shows the skill icon of the member on the field. Its glyph is matched
against the battle icons of the skill of every playable character (CombatSkill.icon_file, tasks/combat/keywords),
for any team.

Measured on the 577 looks of 日渡尘影 I-VII (12-04): among the 3 members of the team 353 of 354 looks right with a score
of 0.45 or more, among all 23 characters 318 of 356. So the team is learned slot by slot during a fight (TeamLearner:
the slot number of the HUD and the icon, a vote) and, once known, only its members are matched.

    matcher = skill_icons()
    hero, score = matcher.identify(image)                  # any character
    hero, score = matcher.identify(image, team.values())   # among the team
"""
from functools import lru_cache

import cv2
import numpy as np

from module.base.imread import imread
from tasks.combat.keywords import CharacterKit

# Both female (199001) and male (199002) protagonists (`星临者`) share identical combat skill icons
# and kits across all custom hairstyles/wardrobe outfits; canonicalize ties cleanly and treat both
# gender IDs as interchangeable in `TeamLearner.slot_of()`.
PROTAGONIST_IDS = frozenset({199001, 199002})
CANONICAL_PROTAGONIST_ID = 199001


def is_protagonist(hero_id: int | None) -> bool:
    return hero_id in PROTAGONIST_IDS


# The skill button of the HUD, the same on the dungeon HUD and the world HUD
SKILL_BUTTON = (857, 428, 937, 508)
# The glyph of the icon on the button is about half the size of the exported icon (128 px)
ICON_SIZES = (60, 64, 68)
# A match below this is no answer
IDENTIFY_SCORE = 0.45
# Votes of a slot before its member counts as known, and the share the winner needs
LEARN_VOTES = 3
LEARN_SHARE = 0.7
# A pixel of the glyph is lit above this. The icon is drawn dark in a sector while the skill cools down, the sector
# shrinking clockwise as the time runs out: the lit share of the glyph rises from ~0.1 (just cast) to ~0.85 of the
# ready share (1 s left). A charge left of a skill with charges keeps the icon lit, with the time to the next charge
# over it (末音 0.85-0.89 of ready)
GLYPH_LIT = 180


def icon_glyph(path):
    """
    Args:
        path (str): An exported battle icon (webp with alpha)

    Returns:
        np.ndarray: The bright glyph of the icon, 255 where lit
    """
    icon = imread(path, cv2.IMREAD_UNCHANGED)
    gray = cv2.cvtColor(icon[..., :3], cv2.COLOR_BGR2GRAY).astype(np.float32)
    alpha = icon[..., 3].astype(np.float32) / 255 if icon.shape[2] == 4 else np.ones(gray.shape, np.float32)
    return ((gray * alpha) > 150).astype(np.uint8) * 255


def button_glyph(image):
    """
    Args:
        image (np.ndarray): Screenshot, RGB

    Returns:
        np.ndarray: The bright glyph on the skill button. The icon is dimmed while the skill cools down, the threshold
            follows the brightness of the button
    """
    x1, y1, x2, y2 = SKILL_BUTTON
    crop = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY).astype(np.float32)
    threshold = max(120., float(np.percentile(crop, 85)))
    return (crop > threshold).astype(np.uint8) * 255


class SkillIcons:
    def __init__(self):
        # hero id -> glyph templates at the sizes of the HUD
        self.templates = {}
        for kit in CharacterKit.instances.values():
            skill = kit.skill('skill')
            if skill is None or not skill.icon_file:
                continue
            glyph = icon_glyph(skill.icon_file)
            self.templates[kit.id] = [cv2.resize(glyph, (size, size), interpolation=cv2.INTER_AREA)
                                      for size in ICON_SIZES]

    def match(self, image, heroes):
        """
        Args:
            image (np.ndarray): Screenshot, RGB
            heroes (iterable[int]): Hero ids

        Returns:
            dict[int, tuple[float, float]]: Hero id -> score of its skill icon on the button, and the share of the glyph
                of its icon lit on the button at that match. Compared with the share of its ready icon, the share tells
                a skill ready, or cooling down and how far.
        """
        glyph = button_glyph(image)
        x1, y1, x2, y2 = SKILL_BUTTON
        gray = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
        out = {}
        for hero in heroes:
            best = (0., 0.)
            for template in self.templates.get(hero, ()):
                result = np.nan_to_num(cv2.matchTemplate(glyph, template, cv2.TM_CCOEFF_NORMED))
                _, score, _, (x, y) = cv2.minMaxLoc(result)
                if score > best[0]:
                    h, w = template.shape
                    lit = float((gray[y:y + h, x:x + w][template > 0] > GLYPH_LIT).mean())
                    best = (float(score), lit)
            out[hero] = best
        return out

    def identify(self, image, candidates=None):
        """
        Args:
            image (np.ndarray): Screenshot, RGB
            candidates (iterable[int]): Hero ids to choose from, None for every character

        Returns:
            tuple[int | None, float]: Hero id and score, None below IDENTIFY_SCORE
        """
        cand_list = list(self.templates) if candidates is None else list(candidates)
        if candidates is not None and any(h in PROTAGONIST_IDS for h in cand_list):
            preferred_protag = next(h for h in cand_list if h in PROTAGONIST_IDS)
        else:
            preferred_protag = CANONICAL_PROTAGONIST_ID
        matches = self.match(image, cand_list)
        best, best_score = None, 0.
        for hero, (score, _) in matches.items():
            if score > best_score:
                best, best_score = hero, score
        if best_score < IDENTIFY_SCORE:
            return None, best_score
        if best in PROTAGONIST_IDS:
            best = preferred_protag
        return best, best_score


@lru_cache(maxsize=1)
def skill_icons():
    return SkillIcons()


class TeamLearner:
    """
    The member of each slot, voted by looks: the slot number on the field (HUD) and the hero of the skill icon.
    A slot is known once it has LEARN_VOTES votes and one hero LEARN_SHARE of them.
    """

    def __init__(self):
        self.votes = {}

    def add(self, slot, hero):
        if slot is None or hero is None:
            return
        if hero in PROTAGONIST_IDS:
            hero = CANONICAL_PROTAGONIST_ID
        slot_votes = self.votes.setdefault(slot, {})
        slot_votes[hero] = slot_votes.get(hero, 0) + 1

    def hero(self, slot):
        """
        Returns:
            int | None: The hero of the slot, None until known
        """
        slot_votes = self.votes.get(slot)
        if not slot_votes:
            return None
        total = sum(slot_votes.values())
        hero, count = max(slot_votes.items(), key=lambda item: item[1])
        if total >= LEARN_VOTES and count / total >= LEARN_SHARE:
            return hero
        return None

    def team(self):
        """
        Returns:
            dict[int, int]: Slot -> hero of the known slots
        """
        return {slot: hero for slot in self.votes if (hero := self.hero(slot)) is not None}

    def slot_of(self, hero):
        want_protag = hero in PROTAGONIST_IDS
        for slot, known in self.team().items():
            if known == hero or (want_protag and known in PROTAGONIST_IDS):
                return slot
        return None
