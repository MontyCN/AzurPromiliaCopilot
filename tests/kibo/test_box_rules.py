"""
Comprehensive unit tests for `tasks.kibo.box_rules` (KiboBox verification & safe-release rule engine).
"""
import pytest

from tasks.kibo.box_rules import (
    BoxReleasePolicy,
    KeepDecision,
    KiboRecord,
    count_stat_grades,
    dna_catalog,
    evaluate_kibo,
    is_gold_gene,
    is_negative_gene,
    normalize_stat_grade,
    parse_kibo_genes,
    plan_box_cleanup,
)


def _ordinary(species_id=500001, slot_index=0, **overrides) -> KiboRecord:
    base = dict(
        species_id=species_id,
        species_name='迅狼',
        is_shiny=False,
        is_starlight=False,
        is_rare=False,
        has_crown=False,
        is_locked=False,
        is_in_team=False,
        is_working=False,
        stats={'hp': 'B', 'atk': 'A', 'def': 'B', 'matk': 'C', 'mdef': 'C', 'spd': 'A'},
        genes=['勇敢·普通'],
        level=1,
        slot_index=slot_index,
    )
    base.update(overrides)
    return KiboRecord(**base)


def _hostile_policy() -> BoxReleasePolicy:
    """Most aggressive release policy possible; hard-lock invariants MUST still win."""
    return BoxReleasePolicy(
        protect_last_of_species=False,
        min_sss_count=99,
        cull_negative_traits=True,
        min_purple_genes=99,
        min_ss_plus_count=99,
        min_level_keep=0,
        keep_work_traits=False,
        keep_gene_names=(),
        keep_species_ids=(),
        max_copies_per_species=1,
    )


# ---------------------------------------------------------------------------
# 1. Self-contained game data & OCR gene parser
# ---------------------------------------------------------------------------

class TestGeneCatalogAndParser:
    def test_catalog_loaded_from_packaged_keywords(self):
        cat = dna_catalog()
        # 232 unique KiboDna CN names + 31 unique HomeTalent CN names
        assert len(cat) >= 260
        assert cat['全能'].is_gold and cat['全能'].rarity == 6 and cat['全能'].grade == 'gold'
        assert cat['勇敢·卓越'].is_gold and cat['勇敢·卓越'].rarity == 5 and cat['勇敢·卓越'].grade == 'gold'
        assert cat['锐不可当'].is_gold and cat['锐不可当'].rarity == 5 and cat['锐不可当'].grade == 'gold'
        assert cat['勇敢·优良'].grade == 'purple' and not cat['勇敢·优良'].is_gold
        assert cat['勇敢·普通'].grade == 'blue' and not cat['勇敢·普通'].is_gold
        assert cat['心理阴影'].is_negative and cat['心理阴影'].grade == 'white'
        assert cat['种植先锋'].category == 'work' and cat['种植先锋'].grade == 'work'

    @pytest.mark.parametrize('name', [
        '心理阴影', '和平主义', '鲁莽', '冲动', '用力过猛',
        '后遗症', '脱力', '节能模式', '恐惧', '虚张声势',
    ])
    def test_all_negative_white_traits(self, name):
        entries = parse_kibo_genes([name])
        assert len(entries) == 1
        e = entries[0]
        assert e.matched is True
        assert e.name == name
        assert e.grade == 'white'
        assert e.is_negative is True
        assert e.is_gold is False
        assert e.category == 'negative'
        assert e.grade_score < 0
        assert is_negative_gene(name) is True
        assert is_gold_gene(name) is False

    @pytest.mark.parametrize('name', [
        '冒险家', '捣蛋鬼', '元气满满', '迎难而上', '影响力', '慧眼无双',
        '第六感', '领袖风范', '干脆利落', '突发奇想', '遇强则强', '狂野心性',
        '幸运星', '沉稳扎实', '无孔不入', '雷厉风行', '灵巧聪慧', '大力士',
        '全神贯注', '越战越勇', '全能', '心急如焚', '幸运', '超凡',
    ])
    def test_all_24_rarity6_gold_genes(self, name):
        entries = parse_kibo_genes([name])
        assert len(entries) == 1
        e = entries[0]
        assert e.matched is True
        assert e.name == name
        assert e.rarity == 6
        assert e.grade == 'gold'
        assert e.is_gold is True
        assert e.is_negative is False
        assert e.grade_score == 639
        assert is_gold_gene(name) is True

    def test_categories_from_pet_dna_type_and_home_talent(self):
        parsed = parse_kibo_genes([
            '勇敢·优良',      # type 1 -> combat
            '节俭·优良',      # type 2 -> utility
            '温柔·优良',      # type 3 -> survival
            '心理阴影',       # type 4 -> negative
            '捣蛋鬼',         # type 5 -> debuff
            '采矿先锋',       # HomeTalent -> work
        ])
        assert [e.category for e in parsed] == ['combat', 'utility', 'survival', 'negative', 'debuff', 'work']

    def test_ocr_noise_normalization_and_fuzzy_recovery(self):
        noisy = [
            '【全能】',
            '★无孔不入(金)',
            '勇敢.卓越',
            '勇敢 卓越',
            '勇敢卓越',
            '心 理 阴 影',
            '种植先锋 Lv.3',
            '采矿先锋 III',
            '先天因子：幸运星',
            '勇敢·卓超',       # 1-char typo -> 勇敢·卓越 (gold)
            '勇敢·普涌',       # 1-char typo -> 勇敢·普通 (blue)
            '心理阴形',        # 1-char typo -> 心理阴影 (negative)
            '无孔不人',        # 1-char typo -> 无孔不入 (gold)
            '大刀士',          # 1-char typo -> 大力士 (gold)
            'KiboDna_533825',  # keyword name -> 超凡
            '531035',          # numeric id -> 和平主义
        ]
        parsed = parse_kibo_genes(noisy)
        assert [e.name for e in parsed] == [
            '全能',
            '无孔不入',
            '勇敢·卓越',
            '勇敢·卓越',
            '勇敢·卓越',
            '心理阴影',
            '种植先锋',
            '采矿先锋',
            '幸运星',
            '勇敢·卓越',
            '勇敢·普通',
            '心理阴影',
            '无孔不入',
            '大力士',
            '超凡',
            '和平主义',
        ]
        assert all(e.matched for e in parsed)
        # Ensure 幸运星 did not get shadowed by shorter 幸运
        assert parsed[8].dna_id == 533813

    def test_ocr_unknown_and_truncated_never_falsely_promoted_to_gold(self):
        parsed = parse_kibo_genes(['', '   ', '勇敢', '完全不存在的词条', 'Lv.20'])
        # Empty/whitespace and pure Lv.20 are skipped
        assert len(parsed) == 2
        for e in parsed:
            assert e.matched is False
            assert e.grade == 'unknown'
            assert e.is_gold is False
            assert e.is_negative is False
            assert e.category == 'unknown'

    def test_multiline_string_input(self):
        parsed = parse_kibo_genes('全能\n心理阴影\n\n采矿先锋 Lv.2')
        assert [e.name for e in parsed] == ['全能', '心理阴影', '采矿先锋']

    def test_stat_grade_normalization(self):
        assert normalize_stat_grade(' sss ') == 'SSS'
        assert normalize_stat_grade('ＳＳ') == 'SS'
        assert normalize_stat_grade('a+') == 'A'
        assert normalize_stat_grade('???') == ''
        counts = count_stat_grades({'hp': 'sss', 'atk': 'ＳＳＳ', 'def': 'SS', 'spd': 'A', 'bad': '99'})
        assert counts == {'SSS': 2, 'SS': 1, 'A': 1}


# ---------------------------------------------------------------------------
# 2. Unbreakable hard-lock invariants
# ---------------------------------------------------------------------------

class TestHardLockInvariants:
    @pytest.mark.parametrize('flag,expected_reason', [
        ({'is_shiny': True}, 'hard_lock:shiny'),
        ({'is_starlight': True}, 'hard_lock:starlight'),
        ({'is_rare': True}, 'hard_lock:rare'),
        ({'has_crown': True}, 'hard_lock:crown'),
        ({'is_locked': True}, 'hard_lock:locked'),
        ({'is_in_team': True}, 'hard_lock:in_team'),
        ({'is_working': True}, 'hard_lock:working'),
    ])
    def test_unbreakable_flag_invariants_beat_hostile_policy_and_negative_traits(self, flag, expected_reason):
        kibo = _ordinary(genes=['心理阴影', '鲁莽'], **flag)
        decision = evaluate_kibo(kibo, policy=_hostile_policy(), species_counts={500001: 10})
        assert isinstance(decision, KeepDecision)
        assert decision.keep is True
        assert decision.lock is True
        assert expected_reason in decision.reasons

    def test_codex_unique_last_specimen_protected_by_default(self):
        # Even with negative trait, last specimen of a species is hard-locked
        kibo = _ordinary(species_id=500042, genes=['心理阴影'])
        dec_one = evaluate_kibo(kibo, BoxReleasePolicy(), species_counts={500042: 1})
        assert dec_one.keep is True and dec_one.lock is True
        assert 'hard_lock:last_of_species' in dec_one.reasons

        dec_missing = evaluate_kibo(kibo, BoxReleasePolicy(), species_counts={})
        assert dec_missing.keep is True and dec_missing.lock is True

        # With >= 2 specimens in box, ordinary specimen is not last-of-species
        dec_two = evaluate_kibo(kibo, BoxReleasePolicy(), species_counts={500042: 2})
        assert dec_two.keep is False and dec_two.lock is False

        # Explicitly disabling protect_last_of_species allows releasing when count == 1
        dec_off = evaluate_kibo(
            kibo,
            BoxReleasePolicy(protect_last_of_species=False),
            species_counts={500042: 1},
        )
        assert dec_off.keep is False and dec_off.lock is False

    @pytest.mark.parametrize('genes', [
        ['全能', '心理阴影'],
        ['★无孔不入(金)', '脱力'],
        ['勇敢.卓越', '和平主义'],
        ['锐不可当', '节能模式'],
    ])
    def test_gold_tier_gene_always_hard_locked_even_with_negative_trait(self, genes):
        kibo = _ordinary(genes=genes)
        dec = evaluate_kibo(kibo, policy=_hostile_policy(), species_counts={500001: 10})
        assert dec.keep is True
        assert dec.lock is True
        assert any(r.startswith('hard_lock:gold_gene:') for r in dec.reasons)

    def test_6sss_always_hard_locked_even_when_min_sss_disabled_or_high(self):
        six_sss = {'hp': 'SSS', 'atk': 'SSS', 'def': 'SSS', 'matk': 'SSS', 'mdef': 'SSS', 'spd': 'SSS'}
        kibo = _ordinary(stats=six_sss, genes=['心理阴影'])
        for min_sss in (0, -1, 7, 99):
            policy = BoxReleasePolicy(protect_last_of_species=False, min_sss_count=min_sss, cull_negative_traits=True)
            dec = evaluate_kibo(kibo, policy=policy, species_counts={500001: 10})
            assert dec.keep is True and dec.lock is True
            assert 'hard_lock:6sss' in dec.reasons

    def test_configured_min_sss_count(self):
        three_sss = {'hp': 'SSS', 'atk': 'SSS', 'def': 'SSS', 'matk': 'A', 'mdef': 'B', 'spd': 'B'}
        two_sss = {'hp': 'SSS', 'atk': 'SSS', 'def': 'SS', 'matk': 'A', 'mdef': 'B', 'spd': 'B'}

        # Default min_sss_count=3 keeps >= 3 SSS even with negative trait
        dec3 = evaluate_kibo(_ordinary(stats=three_sss, genes=['心理阴影']), BoxReleasePolicy(), {500001: 5})
        assert dec3.keep is True and dec3.lock is True
        assert any(r.startswith('hard_lock:sss_count:3>=3') for r in dec3.reasons)

        dec2 = evaluate_kibo(_ordinary(stats=two_sss), BoxReleasePolicy(), {500001: 5})
        assert dec2.keep is False and dec2.lock is False

        # Custom min_sss_count=4 requires 4 SSS
        dec3_strict = evaluate_kibo(_ordinary(stats=three_sss), BoxReleasePolicy(min_sss_count=4), {500001: 5})
        assert dec3_strict.keep is False and dec3_strict.lock is False

        # Custom min_sss_count=2 keeps 2 SSS
        dec2_loose = evaluate_kibo(_ordinary(stats=two_sss), BoxReleasePolicy(min_sss_count=2), {500001: 5})
        assert dec2_loose.keep is True and dec2_loose.lock is True


# ---------------------------------------------------------------------------
# 3. Negative-trait culling & soft keep rules
# ---------------------------------------------------------------------------

class TestNegativeCullingAndSoftRules:
    def test_negative_trait_culls_ordinary_kibo_even_with_soft_rules(self):
        policy = BoxReleasePolicy(
            cull_negative_traits=True,
            keep_work_traits=True,
        )
        kibo = _ordinary(genes=['勇敢·优良', '采矿先锋', '心理阴影'])
        dec = evaluate_kibo(kibo, policy=policy, species_counts={500001: 5})
        assert dec.keep is False
        assert dec.lock is False
        assert dec.reasons == ('cull:negative_trait:心理阴影',)

    def test_purple_factors_stay_whatever_else_the_kibo_has(self):
        # the help of KeepPurpleGenes: 携带任意紫色优良因子的奇波一律保留
        policy = BoxReleasePolicy(cull_negative_traits=True, min_purple_genes=1, max_copies_per_species=1)
        kibo = [_ordinary(genes=['勇敢·优良', '心理阴影'], slot_index=i) for i in range(3)]
        dec = evaluate_kibo(kibo[0], policy=policy, species_counts={500001: 5})
        assert dec.keep and dec.never_release and not dec.lock
        assert plan_box_cleanup(kibo, policy, reserve_per_species=1) == (kibo, [])

    def test_an_unread_kibo_is_never_released(self):
        empty = _ordinary(stats={}, genes=[], unread=('grades', 'factors'))
        dec = evaluate_kibo(empty, _hostile_policy(), {500001: 5})
        assert dec.keep and not dec.lock and dec.reasons == ('unread:grades,factors',)
        plain = [_ordinary(slot_index=i) for i in (1, 2)]
        keep, release = plan_box_cleanup([empty, *plain], _hostile_policy(), reserve_per_species=0)
        assert keep == [empty] and release == plain
        # what is known to be precious is still locked
        assert evaluate_kibo(_ordinary(unread=('factors',), has_gold_factor=True)).lock
        assert evaluate_kibo(_ordinary(unread=('factors',), is_shiny=True)).lock

    def test_disabling_negative_cull_allows_soft_rules_to_keep(self):
        policy = BoxReleasePolicy(cull_negative_traits=False, min_purple_genes=1)
        kibo = _ordinary(genes=['勇敢·优良', '心理阴影'])
        dec = evaluate_kibo(kibo, policy=policy, species_counts={500001: 5})
        assert dec.keep is True
        assert dec.lock is False
        assert 'policy:purple_genes:1>=1' in dec.reasons

    def test_soft_keep_rules_keep_without_hard_lock(self):
        k_work = _ordinary(genes=['种植先锋 Lv.3'])
        dec_work = evaluate_kibo(k_work, BoxReleasePolicy(keep_work_traits=True), {500001: 5})
        assert dec_work.keep is True and dec_work.lock is False
        assert 'policy:work_trait:种植先锋' in dec_work.reasons

        k_gene = _ordinary(genes=['节俭·优良'])
        dec_gene = evaluate_kibo(k_gene, BoxReleasePolicy(keep_gene_names=('节俭·优良',)), {500001: 5})
        assert dec_gene.keep is True and dec_gene.lock is False
        assert 'policy:keep_gene:节俭·优良' in dec_gene.reasons

        k_level = _ordinary(level=45)
        dec_lv = evaluate_kibo(k_level, BoxReleasePolicy(min_level_keep=30), {500001: 5})
        assert dec_lv.keep is True and dec_lv.lock is False
        assert 'policy:level:45>=30' in dec_lv.reasons

        k_species = _ordinary(species_id=500088)
        dec_sp = evaluate_kibo(k_species, BoxReleasePolicy(keep_species_ids=(500088,)), {500088: 5})
        assert dec_sp.keep is True and dec_sp.lock is False

        k_ss = _ordinary(stats={'hp': 'SS', 'atk': 'SS', 'def': 'SS', 'matk': 'A', 'mdef': 'A', 'spd': 'A'})
        dec_ss = evaluate_kibo(k_ss, BoxReleasePolicy(min_ss_plus_count=3), {500001: 5})
        assert dec_ss.keep is True and dec_ss.lock is False


# ---------------------------------------------------------------------------
# 4. Batch cleanup planner (`plan_box_cleanup`)
# ---------------------------------------------------------------------------

class TestPlanBoxCleanup:
    def test_empty_box(self):
        assert plan_box_cleanup([], BoxReleasePolicy()) == ([], [])

    def test_duplicate_species_never_drops_below_reserve_and_keeps_best(self):
        # 4 ordinary copies of species 500001 — none pass hard-lock, yet reserve_per_species=1 must keep the best 1
        k0 = _ordinary(species_id=500001, slot_index=0, genes=['心理阴影'], stats={'hp': 'C', 'atk': 'C'})
        k1 = _ordinary(species_id=500001, slot_index=1, genes=['勇敢·普通'], stats={'hp': 'A', 'atk': 'A'})
        k2 = _ordinary(species_id=500001, slot_index=2, genes=['勇敢·优良'], stats={'hp': 'SSS', 'atk': 'SSS'})
        k3 = _ordinary(species_id=500001, slot_index=3, genes=['鲁莽'], stats={'hp': 'B', 'atk': 'B'})

        keep, release = plan_box_cleanup([k0, k1, k2, k3], BoxReleasePolicy(), reserve_per_species=1)
        assert keep == [k2]
        assert release == [k0, k1, k3]

        # With reserve_per_species=2, keeps k1 and k2 (highest quality, preserving original order)
        keep2, release2 = plan_box_cleanup([k0, k1, k2, k3], BoxReleasePolicy(), reserve_per_species=2)
        assert keep2 == [k1, k2]
        assert release2 == [k0, k3]

    def test_all_duplicates_negative_still_preserves_reserve(self):
        k0 = _ordinary(species_id=500002, slot_index=0, genes=['心理阴影'], level=1)
        k1 = _ordinary(species_id=500002, slot_index=1, genes=['鲁莽'], level=10)
        keep, release = plan_box_cleanup([k0, k1], BoxReleasePolicy(cull_negative_traits=True), reserve_per_species=1)
        # 鲁莽 (-26) beats 心理阴影 (-42) and higher level
        assert keep == [k1]
        assert release == [k0]

    def test_hard_locked_never_demoted_by_max_copies_per_species(self):
        s1 = _ordinary(species_id=500001, slot_index=0, is_shiny=True)
        s2 = _ordinary(species_id=500001, slot_index=1, has_crown=True)
        s3 = _ordinary(species_id=500001, slot_index=2, genes=['全能'])
        s4 = _ordinary(species_id=500001, slot_index=3, is_locked=True)
        s5 = _ordinary(species_id=500001, slot_index=4, is_in_team=True)
        s6 = _ordinary(species_id=500001, slot_index=5, is_working=True)
        junk = _ordinary(species_id=500001, slot_index=6, genes=['心理阴影'])

        keep, release = plan_box_cleanup(
            [s1, s2, s3, s4, s5, s6, junk],
            policy=_hostile_policy(),  # max_copies_per_species=1!
            reserve_per_species=0,
        )
        assert keep == [s1, s2, s3, s4, s5, s6]
        assert release == [junk]

    def test_max_copies_trims_excess_soft_kept_but_preserves_reserve(self):
        p1 = _ordinary(species_id=500010, slot_index=0, genes=['采矿先锋'], level=5)
        p2 = _ordinary(species_id=500010, slot_index=1, genes=['采矿先锋'], level=20)
        p3 = _ordinary(species_id=500010, slot_index=2, genes=['采矿先锋'], level=12)
        policy = BoxReleasePolicy(keep_work_traits=True, max_copies_per_species=2)
        keep, release = plan_box_cleanup([p1, p2, p3], policy=policy, reserve_per_species=1)
        assert keep == [p2, p3]
        assert release == [p1]

    def test_mixed_multi_species_box_and_name_resolution(self):
        # Single specimen with species_id=0 resolved by species_name
        unique_by_name = _ordinary(species_id=0, species_name='迅狼', slot_index=0, genes=['心理阴影'])
        # Separate species with 1 shiny + 2 junk
        shiny_b = _ordinary(species_id=500053, species_name='钻山蜥', slot_index=1, is_shiny=True)
        junk_b1 = _ordinary(species_id=500053, species_name='钻山蜥', slot_index=2)
        junk_b2 = _ordinary(species_id=500053, species_name='钻山蜥', slot_index=3)
        # Single specimen of another species
        unique_c = _ordinary(species_id=500068, species_name='星鳐', slot_index=4)

        kibos = [unique_by_name, shiny_b, junk_b1, junk_b2, unique_c]
        keep, release = plan_box_cleanup(kibos, BoxReleasePolicy(), reserve_per_species=1)
        assert keep == [unique_by_name, shiny_b, unique_c]
        assert release == [junk_b1, junk_b2]
        assert len(keep) + len(release) == len(kibos)

    def test_protect_last_of_species_true_overrides_reserve_zero(self):
        k0 = _ordinary(species_id=500099, slot_index=0)
        k1 = _ordinary(species_id=500099, slot_index=1)
        keep, release = plan_box_cleanup(
            [k0, k1],
            BoxReleasePolicy(protect_last_of_species=True),
            reserve_per_species=0,
        )
        assert len(keep) == 1 and len(release) == 1
