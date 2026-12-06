"""Cache a small, attributed poster collection for an offline-friendly local UI."""
from __future__ import annotations

import concurrent.futures
import json
import subprocess
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "web" / "assets"
# These display aliases do not change the original MovieLens titles or IDs.
FILMS = {
    483: ("卡萨布兰卡", "Casablanca (film)"),
    408: ("超级无敌掌门狗：剃刀边缘", "A Close Shave"),
    513: ("第三人", "The Third Man"),
    318: ("辛德勒的名单", "Schindler's List"),
    603: ("后窗", "Rear Window"),
    657: ("谍网迷魂", "The Manchurian Candidate (1962 film)"),
    302: ("洛城机密", "L.A. Confidential (film)"),
    511: ("阿拉伯的劳伦斯", "Lawrence of Arabia (film)"),
    285: ("秘密与谎言", "Secrets & Lies (film)"),
    654: ("唐人街", "Chinatown (1974 film)"),
    479: ("迷魂记", "Vertigo (film)"),
    474: ("奇爱博士", "Dr. Strangelove"),
    480: ("西北偏北", "North by Northwest"),
    1007: ("等待古夫曼", "Waiting for Guffman"),
    428: ("哈洛与慕德", "Harold and Maude"),
    923: ("大红灯笼高高挂", "Raise the Red Lantern"),
    519: ("碧血金沙", "The Treasure of the Sierra Madre (film)"),
    528: ("杀戮战场", "The Killing Fields (film)"),
    357: ("飞越疯人院", "One Flew Over the Cuckoo's Nest (film)"),
    430: ("鸭羹", "Duck Soup (1933 film)"),
    427: ("杀死一只知更鸟", "To Kill a Mockingbird (film)"),
    313: ("泰坦尼克号", "Titanic (1997 film)"),
    187: ("教父2", "The Godfather Part II"),
    963: ("弹簧刀短片", "Some Folks Call It a Sling Blade"),
    169: ("超级无敌掌门狗：引鹅入室", "The Wrong Trousers"),
    89: ("银翼杀手", "Blade Runner"),
    659: ("毒药与老妇", "Arsenic and Old Lace (film)"),
    136: ("史密斯先生到华盛顿", "Mr. Smith Goes to Washington"),
    520: ("大逃亡", "The Great Escape (film)"),
    172: ("星球大战：帝国反击战", "The Empire Strikes Back"),
    661: ("正午", "High Noon"),
    272: ("心灵捕手", "Good Will Hunting"),
    316: ("尽善尽美", "As Good as It Gets"),
    633: ("圣诞颂歌", "A Christmas Carol (1938 film)"),
    173: ("公主新娘", "The Princess Bride (film)"),
    515: ("从海底出击", "Das Boot"),
    50: ("星球大战", "Star Wars (film)"),
    258: ("超时空接触", "Contact (1997 American film)"),
    100: ("冰血暴", "Fargo (1996 film)"),
    181: ("星球大战：绝地归来", "Return of the Jedi"),
    294: ("大话王", "Liar Liar"),
    286: ("英国病人", "The English Patient (film)"),
    288: ("惊声尖叫", "Scream (1996 film)"),
    1: ("玩具总动员", "Toy Story"),
    300: ("空军一号", "Air Force One (film)"),
    121: ("独立日", "Independence Day (1996 film)"),
    174: ("夺宝奇兵", "Raiders of the Lost Ark"),
    127: ("教父", "The Godfather"),
    56: ("低俗小说", "Pulp Fiction"),
    7: ("十二猴子", "12 Monkeys"),
    98: ("沉默的羔羊", "The Silence of the Lambs (film)"),
    237: ("甜心先生", "Jerry Maguire"),
    117: ("勇闯夺命岛", "The Rock (film)"),
    222: ("星际迷航：第一次接触", "Star Trek: First Contact"),
    204: ("回到未来", "Back to the Future"),
    405: ("碟中谍", "Mission: Impossible (film)"),
    79: ("亡命天涯", "The Fugitive (1993 film)"),
    210: ("夺宝奇兵：圣战奇兵", "Indiana Jones and the Last Crusade"),
    64: ("肖申克的救赎", "The Shawshank Redemption"),
    12: ("非常嫌疑犯", "The Usual Suspects"),
    69: ("阿甘正传", "Forrest Gump"),
    74: ("欲海狂焰", "Faster, Pussycat! Kill! Kill!"),
    102: ("猫儿历险记", "The Aristocats"),
    5: ("叠影谋杀案", "Copycat (film)"),
    256: ("寻找一只猫", "When the Cat's Away (1996 film)"),
    111: ("爱情叩应", "The Truth About Cats & Dogs"),
    171: ("黑店狂想曲", "Delicatessen (1991 film)"),
    242: ("给我一个爸", "Kolya"),
    189: ("超级无敌掌门狗：月球野餐记", "A Grand Day Out"),
    32: ("克鲁伯", "Crumb (film)"),
    209: ("摇滚万万岁", "This Is Spinal Tap"),
    270: ("千钧一发", "Gattaca"),
    18: ("白气球", "The White Balloon"),
    6: ("摇啊摇，摇到外婆桥", "Shanghai Triad"),
    244: ("雪地迷踪", "Smilla's Sense of Snow (film)"),
    221: ("破浪", "Breaking the Waves"),
    129: ("惊世狂花", "Bound (1996 film)"),
    20: ("天使与昆虫", "Angels & Insects"),
    271: ("星河战队", "Starship Troopers (film)"),
    255: ("我最好朋友的婚礼", "My Best Friend's Wedding"),
    266: ("征服者", "Kull the Conqueror"),
    9: ("死囚漫步", "Dead Man Walking (film)"),
    484: ("马耳他之鹰", "The Maltese Falcon (1941 film)"),
    498: ("非洲女王号", "The African Queen (film)"),
    134: ("公民凯恩", "Citizen Kane"),
    531: ("闪亮的风采", "Shine (film)"),
    604: ("一夜风流", "It Happened One Night"),
    656: ("M就是凶手", "M (1931 film)"),
    137: ("狂宴", "Big Night"),
    615: ("三十九级台阶", "The 39 Steps (1935 film)"),
    647: ("乱", "Ran (film)"),
    199: ("桂河大桥", "The Bridge on the River Kwai"),
    462: ("巧克力情人", "Like Water for Chocolate (film)"),
    425: ("天生赢家", "Bob Roberts"),
    530: ("霸王铁金刚", "The Man Who Would Be King (film)"),
    509: ("我的左脚", "My Left Foot"),
    506: ("无因的反叛", "Rebel Without a Cause"),
    487: ("罗马假日", "Roman Holiday"),
}


def curl(url, target=None):
    command = ["curl.exe", "--fail", "--location", "--silent", "--show-error", "--max-time", "20", "--retry", "2", "--retry-delay", "3",
               "--user-agent", "MovieCinema/0.2 (local educational prototype)"]
    if target:
        command += ["--output", str(target)]
    result = subprocess.run(command + [url], capture_output=True, check=True, timeout=75)
    return result.stdout


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    manifest_path = DEST / "posters.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    entries = list(FILMS.items())
    for offset in range(0, len(entries), 40):
        chunk = entries[offset:offset + 40]
        params = {"action": "query", "titles": "|".join(v[1] for _, v in chunk), "prop": "pageimages",
                  "format": "json", "pithumbsize": 600, "pilicense": "any", "redirects": 1}
        payload = json.loads(curl("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params)))
        query = payload["query"]
        aliases = {v["from"]: v["to"] for v in query.get("normalized", []) + query.get("redirects", [])}
        pages = {v["title"]: v for v in query.get("pages", {}).values()}

        def download(entry):
            movie_id, (zh, title) = entry
            resolved = title
            for _ in range(4):
                resolved = aliases.get(resolved, resolved)
            page = pages.get(resolved, {})
            source = page.get("thumbnail", {}).get("source")
            item = {"title_zh": zh, "source_page": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(resolved.replace(" ", "_")),
                    "image_url": source, "image_credit": "Wikipedia / Wikimedia; original poster rights belong to their respective owners."}
            if source:
                target = DEST / f"{movie_id}.jpg"
                try:
                    if not target.exists():
                        curl(source.split("?", 1)[0], target)
                    if target.stat().st_size > 1000:
                        item["poster"] = f"/assets/{movie_id}.jpg"
                except (OSError, subprocess.SubprocessError) as error:
                    reason = getattr(error, "stderr", b"").decode("utf-8", errors="replace").strip()[:150]
                    print(f"Poster {movie_id}: {type(error).__name__} {reason}", flush=True)
            return str(movie_id), item

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            for movie_id, item in pool.map(download, chunk):
                manifest[movie_id] = item
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Prepared {len(manifest)} display records; {sum('poster' in x for x in manifest.values())} cached posters.", flush=True)


if __name__ == "__main__":
    main()
