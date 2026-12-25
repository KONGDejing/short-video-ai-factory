"""按主题从小探的全球信源目录挑选互补入口，不访问网络或投稿。"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from services.factory_source_directory import article_links, shortlist


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", nargs="+")
    parser.add_argument("--region", default="")
    parser.add_argument("--language", default="")
    parser.add_argument("--limit", type=int, default=24)
    parser.add_argument("--days", type=int, choices=(7, 14, 30), default=7,
                        help="优先近7天，不足时补查14天，最多30天")
    parser.add_argument("--article", action="append", help="查全库网址路径，多个语种词可分别给出")
    parser.add_argument("--exclude", action="append", default=[], help="排除已用编号、主机名或网址，可多次使用")
    args = parser.parse_args()
    try:
        data = shortlist(" ".join(args.topic), region=args.region, language=args.language,
                         limit=args.limit, exclude=args.exclude, days=args.days)
        if args.article:
            data["article_index"] = article_links(args.article, limit=args.limit, days=args.days)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
