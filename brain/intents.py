"""Deterministic motion authority. Speech and text share these final-turn rules."""

from __future__ import annotations

import re
from dataclasses import dataclass

from brain.references import deictic_visit
from contracts.messages import Command, Intent


@dataclass(frozen=True)
class Decision:
    intent: Intent
    text: str
    clarify: bool = False
    reference: bool = False


def _request(text: str) -> str:
    """Remove conversational prefixes only from the decision copy of an utterance."""
    return (
        re.sub(
            r"^(?:(?:嗯+|啊|哎|好(?:的|了|嘞)?|那就|那你|麻烦(?:你)?|请(?:你)?|能不能|可以|劳驾)[，,。 ]*)+",
            "",
            text,
        )
        or text
    )


def _quoted(text: str) -> bool:
    return bool(
        re.search(
            r"你(?:刚才)?说(?:的|过|了)?|我(?:没|没有)说|听见.{0,10}说|提到的|是什么意思|这句话|这个词|"
            r"你(?:会|要|能)在什么地方|什么时候|停(?:下(?:来)?)?了(?:吗|没)|"
            r"\b(?:the word|you said|did (?:you|i)|when i say|what does)\b",
            text,
        )
        or re.fullmatch(r'[“「"‘].+[”」"’]', text)
    )


def _finish_at_destination(text: str) -> bool:
    """Separate a destination with a final STOP from a request to halt now."""
    if re.search(
        r"(?:[，,。 ]|^)(?:算了|不[，, ]|现在就|马上|赶快|立刻|等一下|先停|别走)|\b(?:actually|right now|immediately)\b",
        text,
    ):
        return False
    return bool(
        re.fullmatch(
            r"(?:现在|帮我|你|带我|我想|咱们)*(?:去|到|走到|导航到|前往|回到|返回|靠近|走向|找)"
            r".+?(?:在那[儿里]?|到达后|过去后|之后|然后|再|就|并|后|[，, ])*(?:停下(?:来)?|停住|停止|停在那[里儿]?)(?:吧)?",
            text,
        )
        or re.fullmatch(
            r"(?:go|walk|move|navigate|return|take me|head|drive) .+?(?:,? (?:and|then|and then) |, )stop(?: there)?",
            text,
        )
    )


def classify(command: Command) -> Decision:
    raw = command.text.strip()
    if command.kind != "text":
        return Decision(Intent(command.kind), raw, reference=bool(command.report_id))
    text = re.sub(r"\s+", " ", raw.lower().strip("。！？.!? "))
    # Honor the last explicit self-correction, without promoting a quoted
    # question or a courtesy ("嗯，谢谢") to a movement instruction.
    correction = re.split(
        r"(?:不对|说错了|更正一下|算了[，, ]*还是)(?:[，,。 ]+|(?=(?:改|还是|停|先|去|回到)))",
        text,
    )[-1]
    if correction and correction != text:
        text = correction
        raw = correction
    compact = re.sub(r"[\s，。？,.！!、]", "", text)
    if re.fullmatch(
        r"(?:嗯+|好[的呀啊嘞咧]?|对[的了]?|行|我?知道了|听(?:见|懂|清楚)了|收到|明白了?|不用了|谢+(?:你|啦|了)?)+",
        compact,
    ) or re.fullmatch(r"(?:ok(?:ay)?|yes|uh huh|thanks|thank you)", text):
        return Decision(Intent.ACK, raw)
    if _quoted(text):
        return Decision(Intent.QUERY, raw)
    text = _request(text)
    if deictic_visit(text):
        return Decision(Intent.INTERRUPT, raw, reference=True)
    if re.search(
        r"(?:没(?:有)?(?:让|叫|要|想让|要求)你?|并非让你|不是让你)(?:现在|先)?(?:停|暂停|等|走|改|换|继续|取消|结束|去|回)",
        text,
    ):
        return Decision(Intent.ACK, raw)
    if re.search(
        r"^(?:顺便|顺口|我想)?问(?:一?下|你个问题)|\b(?:did you|can you see|is there|have you seen)\b", text
    ):
        return Decision(Intent.QUERY, raw)
    if re.search(
        r"(?:顺便|沿途|路过时).{0,20}(?:观察|看|提醒|告诉|注意|留意)|(?:看到|碰到|发现).{1,60}(?:提醒|告诉)|留意|监测|let me know if",
        text,
    ):
        return Decision(Intent.MONITOR, raw)
    # A compound turn can contain a correction. Prefer the final, explicit
    # clause. A stop quoted in a question should not acquire motion authority.
    if re.search(
        r"(?:为什么|是不是|有没有|什么地方|什么时候|何时|怎么|会不会|还有多远|还要多久|能看到|你记得|还记得|看到了什么|去哪[儿里]?|在哪[里儿]?|到哪|什么颜色|看得见|what |why |where |how |when )",
        text,
    ):
        return Decision(Intent.QUERY, raw)
    final_target = re.search(
        r"(?:不要去|别去|不去).+?[，, 。]+(?:还是)?(?:改(?:为|走|去|到)|换成)(.+)$", text
    )
    if final_target:
        return Decision(Intent.REPLACE, final_target[1])
    if re.search(
        r"^(?:你)?(?:现在|还是|暂时)?(?:先)?(?:别|不要|不用|不许)(?:再)?(?:往前|向前)?(?:走|动|继续|前进|去)|"
        r"^(?:你)?等我(?:回来|一下|一会儿?|说完|准备好)|\b(?:do not|don't) (?:move|continue|go)",
        text,
    ):
        return Decision(Intent.HOLD, raw)
    if re.search(
        r"(?:(?:别|不要|不用|不必|不需要|不是要)(?:先|再)?(?:停|暂停|等|取消|结束|改去|改到|替换|恢复|追加|更改|改变|换目标|改目标)|"
        r"别停下来|(?:do not|don't|never) (?:stop|pause|cancel|replace|resume))",
        text,
    ):
        return Decision(Intent.ACK, raw)
    if re.search(r"^(?:结束本局|终止本局|结束实验|结束所有任务|全部取消|end (?:run|episode)|abort)$", text):
        return Decision(Intent.END, raw)
    if re.search(
        r"^(?:(?:请|先)?取消(?:(?:当前|现在|刚才)的?)?(?:这个|本次)?(?:任务|导航|改道)?|(?:还是)?算了|cancel(?: task)?)$",
        text,
    ):
        return Decision(Intent.CANCEL, raw)
    if re.search(
        r"(?:路过时|沿途|看到.{1,60}(?:提醒|告诉)|留意|注意一下|帮我观察|监测|keep an eye|watch for|let me know if)",
        text,
    ):
        return Decision(Intent.MONITOR, raw)
    if re.search(
        r"^(?:嗯[,，。 ]*)?(?:请你?|可以|好[的了]?[,， ]*)?(?:继续|恢复|接着走|接着刚才|走吧|resume|continue|carry on)",
        text,
    ):
        return Decision(Intent.RESUME, raw)
    append = re.match(
        r"^(?:完成(?:(?:当前|这个|现在)的?)?(?:任务|目标)?[，, ]*(?:之|以)?后|做完(?:以后|之后|后)|"
        r"等(?:你|我们)?(?:到达|到了)(?:那[里儿]|目的地|终点)(?:以?后)?|到达后|接下来|然后|追加|下一步|之后|"
        r"after (?:that|this)|then|append)[，,：: ]*(?:再|然后)?(.+)",
        text,
    )
    if append:
        return Decision(Intent.APPEND, append[1])
    replace = re.search(
        r"(?:改去|改到|改走|换成|替换(?:成|为)?|改为|目标改成|不去.+?了[,， ]*(?:改(?:去|到)?|(?=去))|"
        r"我(?:是)?想让你(?=回到|去|走到)|instead[, ]+|change (?:destination|goal) to )(.+)",
        text,
    )
    if replace:
        return Decision(Intent.REPLACE, replace[1])
    temporary = re.search(
        r"(?:先|临时|顺路|顺便|插入|中途|detour to |first )[,，:： ]*((?:去|到|往|回|带我|走|看看|go |return ).+)",
        text,
    )
    if temporary:
        target = re.sub(
            r"[,，。 ]*(?:然后|之后|完了|完成后)(?:再)?(?:回来|接着走|继续(?:原(?:来|先)?的?任务)?|恢复原任务)$",
            "",
            temporary[1],
        )
        return Decision(Intent.INTERRUPT, target)
    if re.search(r"停在(?:原地|这儿|这里|当前位置)|原地停|就地停|\bstop (?:here|where you are)\b", text):
        return Decision(Intent.HOLD, raw)
    if _finish_at_destination(text) or re.match(r"^(?:停在|stop (?:at|near|next to|beside) ).+", text):
        return Decision(Intent.REPLACE, raw)
    if re.search(
        r"(?:先别走|暂停|停止|停一?下|别动|等一?下|停住|先停|停一停|原地等|别走了|不要动|\b(?:stop|hold on|wait|pause|freeze)\b)",
        text,
    ) or compact in {"停", "等等", "等会", "先等等", "等一会", "等会儿"}:
        return Decision(Intent.HOLD, raw, "等" in text)
    if re.fullmatch(r"(?:不是)?(?:回去|回来|返回|往回走|走回去|goback)", compact):
        return Decision(Intent.HOLD, raw, True)
    if re.match(
        r"^(?:请|麻烦|现在|帮我|你|带我|咱们|我想|我想要)*(?:去|到|走到|导航到|前往|回到|返回|回|找|靠近|走向|go |walk |navigate |take me |return |find |head )",
        text,
    ):
        return Decision(Intent.REPLACE, raw)
    return Decision(Intent.QUERY, raw)


def _explicit_visits(text: str) -> tuple[str, ...]:
    """Keep the route to each explicit visit. Ordinary turns and landmarks
    remain attached to the following destination, including the last stop.
    """
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) < 2 or not re.search(r"\b(?:stop|finish)\b", sentences[-1], re.I):
        return ()
    boundary = re.compile(
        r"(?:^|,\s+|\band\s+)(?:first\s+|next\s+|then\s+)?(?:visit|approach)\s+(?:the|a|an)\s+", re.I
    )
    stages, group = [], []
    for sentence in sentences[:-1]:
        group.append(sentence)
        if not (match := boundary.search(sentence)):
            continue
        if re.search(
            r"\b(?:then|until|before|past|turn|enter|leave|go straight)\b", sentence[match.end() :], re.I
        ):
            continue
        if not stages and not re.search(r"\bvisit\b|\bfirst approach\b", sentence, re.I):
            continue
        stages.append(" ".join(group))
        group = []
    if not 1 <= len(stages) < 6:
        return ()
    return (*stages, " ".join([*group, sentences[-1]]))


def plan_stages(instruction: str, *, explicit_visits=True) -> tuple[str, ...]:
    """Split only explicit independent visits and returns. Route landmarks stay intact."""
    text = instruction.strip()
    if re.search(r"[\u4e00-\u9fff]", text):
        # In an explicit multi-goal request, do not let a later return clause
        # turn the first visit into an immediate request to go home.
        parts = re.split(
            r"[，,。；;\s]*(?:之后再|接着再|然后再?|再)(?=(?:去|到|前往|找|回到|返回|走到|靠近|带我去))",
            text,
        )
        if (
            2 <= len(parts) <= 6
            and all(p.strip() for p in parts)
            and re.search(r"(?:去|到|前往|找|靠近|带我去)", parts[0])
            and not re.search(r"(?:路过|经过|穿过|直走|转弯|左转|右转|穿行)", parts[0])
        ):
            return tuple(p.strip() for p in parts)
        return (text,)
    targets = re.match(r"Find every (.+?)(?: in this scene\.|\.(?=\s+Approach every\b))", text, re.I)
    if targets:
        groups = re.split(
            r"(?:,\s*(?:and\s+)?|\s+and\s+)every\s+" if explicit_visits else r",? and every ",
            targets[1],
            flags=re.I,
        )
        return tuple(
            "Find every " + g + ". Approach each distinct match and stop beside the last one."
            for g in groups
        )
    split = re.split(
        r"(?<=[.!?])\s+(?=Then return to (?:the (?:place|spot|point) where you started|your original starting))",
        text,
        flags=re.IGNORECASE,
    )
    if len(split) == 2:
        return tuple(split)
    if explicit_visits and (route := _explicit_visits(text)):
        return route
    if not re.search(
        r"\b(?:take me (?:first )?to|go first to|visit|first (?:go|head|walk|navigate) to)\b",
        text,
        re.IGNORECASE,
    ):
        return (text,)
    if re.search(
        r"\b(?:turn|pass|continue|left at|right at|follow|past|through the hall|enter)\b",
        text,
        re.IGNORECASE,
    ):
        return (text,)
    parts = re.split(
        r"[,.]\s+(?=(?:(?:and |then )?(?:finish|stop) (?:at|beside|by|next to)\b"
        r"|(?:then|next) (?:to|visit|go to|head to|check|the)\b))",
        text,
        flags=re.IGNORECASE,
    )
    if not 2 <= len(parts) <= 6:
        return (text,)

    def normalize(p: str):
        p = re.sub(r"^(?:and|then|next)\s+", "", p, flags=re.IGNORECASE)
        p = re.sub(r"^(?:finish|stop)\s+(at|beside|by|next to)\s+", r"Go \1 ", p, flags=re.IGNORECASE)
        p = re.sub(r"^Go at ", "Go to ", p)
        p = re.sub(r"^to ", "Go to ", p)
        p = re.sub(r"^the ", "Go to the ", p)
        return p.rstrip(".") + "."

    return tuple(normalize(p) for p in parts)
