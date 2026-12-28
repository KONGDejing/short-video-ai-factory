"""Offline tests. No creator session required."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platform_review_probe as probe


WORK = {"key": "carrier", "id": "0123456789abcdef", "title": "第四艘航母", "date": "2026.12.21"}
DY = dict(WORK, id="7123456789123456789")
CLEAN = {"is_delete": False, "is_prohibited": False, "is_private": False, "private_status": 0}
DESCRIPTION = DY["date"] + " 来源：新华社、国防部 AI配音剪辑 #航母"


def pair(label="", flags=CLEAN):
    data = dict(aweme_id=DY["id"], item_title=DY["title"], desc=DESCRIPTION, status=flags)
    c = dict(text=DY["title"] + "\n" + DESCRIPTION, refs=[], labels=[label])
    return c, list(probe._records("douyin", data, None))


def card(work=WORK, status="已发布"):
    return dict(text=work["title"] + "\n" + work["date"], labels=[status], refs=[work["id"]])


class ProbeTests(unittest.TestCase):
    def test_one_list_per_site(self):
        other = dict(WORK, key="other", id="0123456789abcdez")
        with patch.object(probe, "_collect", return_value=([card()], [])) as read:
            rows = probe.observe("kuaishou", [WORK, other])
            read.assert_called_once()
        self.assertEqual(rows["carrier"]["status"], "published")
        self.assertEqual(rows["carrier"]["url"], "https://www.kuaishou.com/short-video/" + WORK["id"])
        self.assertEqual(rows["other"], probe._blank())

    def test_no_title_or_id_only_in_caption(self):
        for c in (dict(card(), text="另一条"), dict(card(), refs=[WORK["id"] + "1"]),
                  dict(card(), refs=[], text=WORK["title"] + "\n" + WORK["id"])):
            self.assertEqual(probe._resolve("kuaishou", WORK, [c], []), probe._blank())

    def test_no_cross_record_join(self):
        records = list(probe._records("douyin", [{"aweme_id": DY["id"], "title": "旧片"},
                       {"aweme_id": "7123456789123456788", "title": DY["title"], "status": "已发布"}],
                       {DY["id"]}))
        self.assertEqual(probe._resolve("douyin", DY, [card()], records), probe._blank())

    def test_status_requires_own_verified_item(self):
        data = {"data": [{"photoId": WORK["id"], "caption": WORK["title"] + "\n简介"}]}
        records = list(probe._records("kuaishou", data, {WORK["id"]}))
        found = probe._resolve("kuaishou", WORK, [dict(card(), refs=[])], records)
        self.assertTrue(found["identity_ok"])
        self.assertEqual(found["status"], "unknown")
        self.assertEqual(found["label"], "")

    def test_labels_and_priority(self):
        for label, expected in (("审核中", "reviewing"), ("减少推荐", "limited"),
                                ("转码中", "processing"), ("审核未通过", "rejected")):
            c = dict(card(), labels=["已发布", label])
            row = probe._resolve("kuaishou", WORK, [c], [])
            self.assertEqual((row["label"], row["status"]), (label, expected))

    def test_missing_label_and_private_veto(self):
        self.assertEqual(probe._resolve("douyin", DY, [card(DY, "")], [])["status"], "unknown")
        data = {"aweme_id": DY["id"], "title": DY["title"], "status": {"is_private": True}}
        records = list(probe._records("douyin", data, {DY["id"]}))
        self.assertEqual(probe._resolve("douyin", DY, [card(DY)], records)["status"], "unknown")

    def test_douyin_self_only_audit_overrides_clear_flags(self):
        # The portal can restrict visibility without changing user privacy flags.
        label = "限制自己可见"
        c, records = pair(label)
        c["labels"].extend(["已发布", label])
        row = probe._resolve("douyin", DY, [c], records)
        self.assertTrue(row["identity_ok"])
        self.assertEqual((row["status"], row["label"]), ("limited", label))
        self.assertFalse(row.get("clear"))

    def test_link_and_no_private_text(self):
        data = {"share_info": {"share_url": "https://www.iesdouyin.com/share/video/" + DY["id"] + "/?a=0"},
                "title": DY["title"], "audit_status": "审核中", "private": "private"}
        records = list(probe._records("douyin", data, {DY["id"]}))
        row = probe._resolve("douyin", DY, [], records)
        self.assertEqual(row["status"], "reviewing")
        self.assertNotIn("private", str(row))
        self.assertNotIn("?", row["url"])

    def test_canonical_aweme_id_and_conflicting_share_link(self):
        data = {"aweme_id": DY["id"], "item_id": 0, "title": DY["title"],
                "share_url": "https://www.iesdouyin.com/share/video/" + DY["id"] + "/"}
        records = list(probe._records("douyin", data, {DY["id"]}))
        self.assertEqual(probe._resolve("douyin", DY, [], records)["id"], DY["id"])
        data["share_url"] = "https://www.douyin.com/video/7123456789123456788"
        self.assertEqual(list(probe._records("douyin", data, {DY["id"]})), [])

    def test_unverified_review_badge_is_not_attributed(self):
        row = probe._resolve("kuaishou", WORK, [dict(card(WORK, "审核中"), refs=[])], [])
        self.assertEqual(row, probe._blank())

    def test_dated_copy_binds_review_without_dom_id(self):
        c, records = pair("审核中")
        result = probe._resolve("douyin", DY, [c], records)
        self.assertEqual(result["status"], "reviewing")
        self.assertNotIn("clear", result)
        for altered in (dict(c, text=c["text"].replace("新华社", "央视")),
                        dict(c, text=c["text"] + "另一版"),
                        dict(c, refs=["7123456789123456788"]),
                        dict(c, text=c["text"].replace("12.21", "12.22"))):
            row = probe._resolve("douyin", DY, [altered], records)
            self.assertEqual(row["status"], "unknown")
            self.assertNotIn("clear", row)

    def test_namesakes_never_share_status(self):
        c, records = pair("审核中")
        other = dict(aweme_id="7123456789123456788", desc=DESCRIPTION, title=DY["title"])
        for cards, rows in (([c, c], records),
                            ([c], records + list(probe._records("douyin", other, None)))):
            row = probe._resolve("douyin", DY, cards, rows)
            self.assertEqual(row["status"], "unknown")
            self.assertNotIn("clear", row)

    def test_clean_flags_without_badges_are_not_publication(self):
        c, records = pair()
        row = probe._resolve("douyin", DY, [c], records)
        self.assertTrue(row["clear"])
        self.assertEqual(row["status"], "unknown")
        for flags in ({}, {"is_private": False}, dict(CLEAN, private_status=1)):
            c, records = pair(flags=flags)
            self.assertNotIn("clear", probe._resolve("douyin", DY, [c], records))
        self.assertNotIn("clear", probe._resolve("douyin", dict(DY, date=""), [c], records))

    def test_copyright_warnings_are_badges_not_titles(self):
        for warning in ("涉及版权", "版权问题", "侵权", "疑似搬运", "高度相似", "与他人作品高度相似"):
            c, records = pair(warning)
            row = probe._resolve("douyin", DY, [c], records)
            self.assertEqual((row["status"], row["label"]), ("limited", warning))
            topic = dict(DY, title=warning)
            row = probe._resolve("douyin", topic, [card(topic, warning)], [])
            self.assertEqual(row["status"], "unknown")

    def test_unavailable_and_invalid_id(self):
        with patch.object(probe, "_collect", side_effect=TimeoutError) as read:
            self.assertEqual(probe.observe("kuaishou", [dict(WORK, id="")])["carrier"], probe._blank())
            read.assert_not_called()
            self.assertEqual(probe.observe("kuaishou", [WORK])["carrier"], probe._blank())
        with self.assertRaises(ValueError):
            probe.observe("douyin", [dict(DY, key=str(n)) for n in range(21)])


if __name__ == "__main__":
    unittest.main()
