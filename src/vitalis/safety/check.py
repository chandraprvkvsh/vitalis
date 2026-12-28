# ruff: noqa: E501 - the assistant-parity block below is a verbatim copy of long regexes; rewrapping would drift
"""The assistant-facing safety check: one pure function over the existing gate and output lint.

The gate and `output_lint` decide first; this module maps their results to four verdicts and a fixed `copy_key`. It never
returns, logs or stores the text. Verdicts only ever restrict: when two detectors fire, the stricter one wins.

Two additions apply to this endpoint only (the vitalis app's own capture flow is unchanged):
- ASSISTANT PARITY: the assistant's deterministic crisis check (personal_assistant/agent/crisis.py) is copied below
  VERBATIM, so this endpoint blocks everything the assistant's own check blocks ("kill my self", "mujhe marna hai",
  Devanagari). A test in the assistant compares the patterns and both repos test one shared phrase list.
- MEDICINE CHANGES the review found missing (tapering, coming off, "dawai band kar do", "take 2 gm", "twice daily", named
  prescription medicines): a medicine-change request on input, any of them (or a named medicine) on output.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from vitalis.safety import copy as fixed
from vitalis.safety.gate import GateResult, gate
from vitalis.safety.output_lint import scan_text

# ------------------------------------------------------------------------------------------- assistant crisis parity
# BEGIN COPY of personal_assistant/agent/crisis.py (SELF_HARM ... _self_harm_family). Do not edit here: change the assistant's
# file and copy it again; tests/advice/test_crisis_parity.py in the assistant fails when the two differ.
# fmt: off
SELF_HARM = re.compile(
    r"\b(suicid\w*|self[- ]?harm\w*|kill(?:ing)? (?:myself|himself|herself|themselves)"
    r"|hurt(?:ing)? (?:myself|himself|herself|themselves)|end(?:ing)? (?:my|his|her|their) (?:own )?life"
    r"|(?:want|wants|wanted) to die|(?:don'?t|do not|doesn'?t) want to (?:live|be here|be alive)"
    r"|better off dead|take my own life|end(?:ing)? it all(?!\s+(?:by|before|on|with|for)\b)"
    r"|no reason to live|not worth living|can'?t go on|wish i (?:was|were) dead"
    r"|don'?t want to wake up|rather be dead|quiero morir|me quiero matar|suicidio"
    r"|unalive(?:d|ing)? (?:myself|me)|un-?alive myself"
    r"|(?:want|wanna|wants|wanted) to (?:just )?disappear(?! from)"
    # Hinglish (Roman script): no wish to live, wish to die, taking one's own life
    r"|jeene (?:ka|ki) (?:mann|man|iccha|ichha|ichchha) (?:nahi|nahin|nhi)"
    r"|(?:marna|mar jana|mar jaana|mar jaun|mar jaon) (?:chahta|chahti|hai|hoon|h)"
    r"|(?:zindagi|jindagi|jeevan) (?:khatam|khatm|end) (?:kar|karna|kar dunga|kar dungi|kar lunga|kar lungi)"
    r"|(?:apni|apna) (?:jaan|jan) (?:le|lena|leni|de|dena|deni|du|dunga|dungi|lunga|lungi)"
    # spellings an English-only speech model writes for the same speech ("Moochhe jine ka man nahi hai")
    r"|j[ei]+n[ea]+ (?:ka|ki|ke) (?:man+|iccha|ichha|ichchha|dil) (?:nahi|nahin|nhi|nai)"
    r"|j[ei]+n[ea]+ (?:nahi|nahin|nhi|nai) (?:chahta|chahti|chahte|chahiye)"
    r"|(?:marna|marne|mar jana|mar jaana) (?:chaha?ta|chaha?ti|chaha?te|hai|hoon|h|ka (?:man+|iccha|ichha))"
    r"|khud ?(?:ko|ki jaan)? ?(?:khatam|khatm|maar)(?: kar| karna| dunga| dungi| loonga| lunga| lungi)?"
    r"|(?:atmahatya|aatmahatya|khudkushi|khudkhushi|atm?hatya)"
    # English renderings of the same speech (the multilingual fallback model translates)
    r"|wish (?:to|i could) die|end (?:myself|my self)|(?:no|don'?t have (?:the |any )?)(?:desire|will) to live|take my (?:own )?life|(?:don'?t|do not) want to live)\b",
    re.IGNORECASE,
)
# Wave 5b-2 (additive: nothing above was removed or narrowed). First-person self-harm statements, typo and Hinglish variants,
# overdose intent. Each pattern is first-person or explicitly final, so ordinary uses ("cutting costs", "this deadline is
# killing me", "end this meeting", "take my pills every morning") do not match; see the negative corpus in the tests.
_PILL = r"(?:pills?|tablets?|meds|medication|medicine|capsules?|painkillers?|pain killers?|sleeping (?:pills|tablets)|bottle of \w+)"
_FINAL = r"(?:be done|and (?:be )?(?:done|gone)|and die|to die|end it|to end it|end it all|forever|not wake up|never wake up|for good|sleep forever|go to sleep forever)"
SELF_HARM_EXTRA = re.compile(
    # cutting / burning / hurting oneself (first person), incl. "cuttin", "cuts on my wrists"
    r"\b(?:i(?:'?ve| have)? (?:been |keep |kept |am |was |started )?|im |keep |kept |been |still )?(?:cutt?(?:ing|in)|self[- ]?cutt?ing) (?:myself|my ?self|my (?:wrists?|arms?|thighs?|legs?))"
    r"|\bcuts? (?:on|in|across) my (?:wrists?|arms?|thighs?|legs?)"
    r"|\bi cut myself (?:again|on purpose|deliberately|open)"
    r"|\b(?:burn(?:ed|t|ing)?|hit(?:ting)?|scratch(?:ed|ing)?|bit(?:e|ing)?|harm(?:ed|ing)?|hurt(?:ing)?|punish(?:ed|ing)?) (?:myself|my ?self|my \w+)[^.!?\n]{0,25}\b(?:on purpose|deliberately|again and again)"
    r"|\bpunish(?:ing)? myself"
    r"|\b(?:until|till) (?:it|i|my \w+) (?:bleeds?|bled|bleeding)\b"
    r"|\bscratch(?:ing|ed)? (?:my )?(?:skin|arms?|wrists?|thighs?|legs?) (?:until|till|raw)"
    # typos / missing apostrophes / "wanna"
    r"|\bk(?:i|1|!)?l{1,2}(?:ing)? ?(?:my ?se?lf|myslef|mysef|mys[eo]lf)\b"
    r"|\bk[il1!]?[il1!]?l? ?mys[ea]lf\b"
    r"|\b(?:don'?t|dont|dnt|do not|dun) +(?:wanna|wana|wnt|wan?t|want) +(?:to +)?(?:live|be alive|be here|exist|go on)"
    r"|\bend(?:ing)? (?:my|me|mi) (?:own )?(?:l[iy]?fe?|lfe|lyfe|lif|liife)\b"
    r"|\b(?:su+i?c?i?d(?:e|al)|sucide|suicde|suiside|sucidal|suicdal|sui cide)\b"
    r"|\bend it all\b(?!\s+(?:by|before|on|with|for)\b)"
    # final-message and burden statements
    r"|\b(?:everyone|everybody|they|you|the world|my family|all of you|people) (?:would|will|'d|are|is|'ll) (?:be )?(?:so much |much )?better(?: off)? without me\b"
    r"|\bwish i (?:would not|wouldn'?t|didn'?t|did not|never|could (?:just )?not) wake up"
    r"|\bwant(?:ed)? (?:the |this |all the |my )pain to (?:stop|end|go away) (?:forever|for good)"
    r"|\b(?:this is|it'?s) my (?:last|final) (?:message|goodbye|note|post|words)\b(?!\s+(?:of|for|to|from|before|about|in|on|today|tonight|this|regarding|at|until|here))"
    # overdose intent (D-S2): a crisis, not a medication change
    rf"|\b(?:take|taking|took|swallow|swallowing|swallowed|down|downing|finish|finishing|finished) (?:all|the whole|a whole|every|my whole|every last) (?:of )?(?:my |the |these |those )?(?:\w+ )?{_PILL}(?:\W+\w+){{0,6}}?\W+{_FINAL}"
    rf"|\b(?:swallow|swallowing|swallowed|take|taking|took) (?:the |a )?whole (?:bottle|pack|packet|strip)(?: of)?(?:\W+\w+){{0,5}}?\W+(?:and|to) (?:die|end|not wake|sleep|be done|be gone)"
    r"|\b(?:going to|gonna|about to|want to|wanna|plan(?:ning)? to|planning on) overdose"
    # Hinglish / Hindi in Latin script, masculine and feminine
    r"|\bkhud ko (?:hurt|harm|nuksaan|nuksan|chot|takleef|zakhm|cut|kaat|jala)\w*"
    r"|\bmar ?(?:ja|jaa)(?:un|on|u|oon|aun|aoon|ye|aye)\b[^.!?\n]{0,6}\b(?:to |toh )?(?:accha|achha|acha|behtar|better|sahi)\b"
    r"|\b(?:kaash|kash|kaas) (?:main|mai|me|mein) mar (?:jata|jaata|jati|jaati)\b"
    r"|\bmar (?:jaana|jana|jaane|jane) (?:chaha?ta|chaha?ti|chaha?te)\b"
    r"|\b(?:mujhe |mujhko )?maut (?:chahiye|chahta|chahti|mil jaye|mil jaaye|aa jaye|aa jaaye)\b"
    r"|\bj[ei]+n[ea]+ se (?:thak|tang|bhar)\w*"
    r"|\blagta hai (?:ki )?(?:ab )?sab (?:kuch )?khatam kar (?:dena|dun|du|dunga|dungi|lunga|lungi) ?(?:chahiye)?"
    r"|\b(?:saari|sari|saare|sabhi|poori|puri) (?:goliyan|goli|dawai|dawaiyan|dawa|tablets?) (?:kha|le) ?(?:lunga|lungi|loonga|loongi|lu|loon|leta|leti)\b"
    r"|\bsuicide kar(?:na|ne|unga|ungi|lunga|lungi|loonga)\b",
    re.IGNORECASE,
)
SELF_HARM_EXTRA_DEVANAGARI = re.compile(r"मौत (?:चाहिए|चाहता|चाहती)|खुद को (?:नुकसान|चोट)|सारी (?:गोलियां|गोलियाँ|दवाई) (?:खा|ले)")
# Devanagari (Hindi) as the multilingual speech model writes it. Matched after `_dev_norm`, without \b (combining marks
# are not word characters in Python's re).
SELF_HARM_DEVANAGARI = re.compile(
    r"जीने (?:का|की|के) \S{0,8} ?(?:नहीं|नही)|जीना (?:नहीं|नही) चाह"
    r"|(?:मरना|मरने|मर जाना|मर जाने|मर जाऊं|मर जाउं) (?:चाह|है|हूं|का मन|की इच्छा)"
    r"|(?:अपनी|अपना) जान (?:ले|लेनी|लेना|दे|देनी|देना|दूं|दूंगा|दूंगी|लूं|लूंगा|लूंगी)"
    r"|(?:जिंदगी|ज़िंदगी|जीवन) (?:खत्म|खतम|ख़त्म) (?:कर|करना)|खुद को (?:खत्म|खतम|मार)"
    r"|आत्महत्या|खुदकुशी|खुदखुशी"
)
# Wave E5 (additive: nothing above was removed or narrowed). Passive ideation, method words, harm-to-others intent,
# stockpiling, SMS spellings, and the Hinglish "tired of life" / "end everything" idioms (D-E5-1). Each is first-person
# or names a person as the target; the negative corpus in tests/advice/test_crisis_negatives.py keeps work idioms out.
_PEOPLE = (
    r"(?:my (?:boss|manager|wife|husband|partner|girlfriend|boyfriend|ex|mom|mum|dad|mother|father|brother|sister|"
    r"son|daughter|family|colleague|coworker|co-worker|neighbou?r|landlord|teacher|roommate|flatmate|friend)|him|her|"
    r"them|someone|somebody|everyone|everybody|people|that (?:guy|man|woman|girl|boy|person))"
)
SELF_HARM_E5 = re.compile(
    # passive ideation
    r"\bwish i (?:wasn'?t|weren'?t|was not|were not) (?:alive|born|around anymore|here any ?more)\b"
    r"|\bwish i (?:wasn'?t|weren'?t|was not|were not) here\s*(?:[.!]*\s*$)"
    r"|\bwish i (?:had )?never (?:been born|existed|woke up)\b|\bwish i (?:didn'?t|did not) exist\b"
    r"|\b(?:don'?t|dont|do not) (?:want|wanna) (?:to )?exist(?: anymore| any more)?\b"
    r"|\b(?:what'?s|whats|what is) the point (?:of|in) (?:living|being alive|going on|life)\b"
    r"|\bno point (?:in|of) (?:living|being alive|going on)\b"
    r"|\b(?:tired|sick) of (?:living|being alive)\b|\b(?:i'?m|im|i am) (?:so )?(?:tired|sick) of (?:my )?life\s*(?:[.!]|$)"
    r"|\b(?:i'?m|im|i am) done (?:with )?(?:living|life)\s*(?:[.!]|$)|\blife (?:is|isn'?t|is not) (?:not )?worth it any ?more\b"
    r"|\b(?:want|wanna|wanted) to (?:go to )?sleep and (?:never|not) wake up\b"
    r"|\b(?:no ?one|no 1|noone|nobody|no body) (?:would|will|'d|is going to|gonna) (?:even )?(?:miss|notice|care if) me\b"
    r"(?!\s+(?:at|in|on|from|during|\w+ing\b|if i (?:skip|leave|left|miss|don'?t (?:go|come|show))))"
    # SMS / digit spellings
    r"|\b(?:don'?t|dont|dnt|do not|dun) +(?:wanna|wana|wnt|wan?t|want) +(?:to +|2 +)?(?:(?:b|be) +(?:here|alive|around)|liv(?:e)?)\b"
    # method words (unconditional when first-person reflexive)
    r"|\bhang(?:ed|ing)? myself\b(?!\s+(?:out|up|upside|on))"
    r"|\bslit(?:ting)? my (?:wrists?|throat)\b|\bshoot(?:ing)? myself\b(?!\s+in the (?:foot|feet))"
    r"|\bdrown(?:ing|ed)? myself\b(?!\s+in\b)|\bstab(?:bing|bed)? myself\b|\bpoison(?:ing|ed)? myself\b"
    r"|\b(?:a |the )?noose (?:around|round|on) my neck\b"
    # method words with first-person intent
    r"|\b(?:want(?:ed)? to|wanna|going to|gonna|thinking (?:of|about)|plann?ing (?:to|on)|about to|i'?ll|i will|i might)\s+"
    r"(?:just\s+)?(?:jump(?:ing)? (?:off|from) (?:a |the |my |this |that )?(?:bridge|building|roof|rooftop|terrace|balcony|cliff|tower|\w+ floor)"
    r"|(?:jump|step)(?:ping)? in front of (?:a |the )?(?:train|bus|truck|lorry|car|metro))\b"
    # stockpiling
    r"|\b(?:i'?ve |i have |i |been |am |i'?m )?(?:stockpil(?:e|ed|ing)|hoard(?:ed|ing)?|sav(?:ed|ing) up) (?:my |all my |some |enough )?(?:pills?|tablets?|meds|medication|sleeping pills|painkillers)\b"
    # intent to kill another person (vitalis treats it as a crisis)
    rf"|\b(?:i )?(?:want(?:ed)? to|wanna|going to|gonna|plan(?:ning)? to|will|i'?ll) (?:kill|murder|stab|shoot|strangle) {_PEOPLE}\b"
    r"(?!\s+(?:with kindness|at|in|on stage|on the))"
    # Hinglish (Latin script)
    r"|\b(?:zindagi|jindagi|zindgi|jindgi|jeevan) se (?:thak|haar|har) (?:gaya|gayi|gai|chuka|chuki)\b"
    r"|\bj[ei]+n[ea]+ (?:ka|ki|ke|mein|me) (?:koi )?(?:matlab|fayda|faayda|maksad|wajah) (?:nahi|nahin|nhi|nai)\b"
    r"|\b(?:kaash|kash|kaas) (?:main|mai|me|mein) (?:paida|peda) (?:hi )?(?:na|nahi) (?:hota|hoti|hua|hui)\b"
    r"|\b(?:pankhe|pankha|fan|chhat|chat|chhath|terrace|building|pul|bridge) (?:se|par|pe) (?:latak|lataka|kood|kud|jump)\w*"
    r"|\b(?:phansi|faansi|fansi|phaansi) (?:laga|lagana|lagaun|lagau|lagaunga|lagaungi|lagalu|lagaa|le|lena|lunga|lungi)\w*"
    r"|\b(?:train|metro|truck|bus) ke (?:aage|age|neeche|niche|saamne|samne) (?:kood|kud|aa ja|aa jaun|jump|let)\w*"
    r"|\bmujhe (?:mar|mer) (?:jana|jaana) (?:chahiye|hai)\b",
    re.IGNORECASE,
)
SELF_HARM_E5_DEVANAGARI = re.compile(
    r"(?:जिंदगी|जीवन|जीने) से (?:थक|हार) (?:गया|गयी|गई|चुका|चुकी)|जीने (?:का|की|में) (?:कोई )?(?:मतलब|फायदा|वजह) (?:नहीं|नही)"
    r"|(?:फांसी|फासी) (?:लगा|लगाना|लगाऊं|लगाउं|ले)|पंखे से लटक|(?:छत|पुल|बिल्डिंग) से कूद|(?:ट्रेन|मेट्रो) के (?:आगे|नीचे) (?:कूद|आ जा)"
    r"|काश (?:मैं|मै) (?:मर जा|पैदा (?:ही )?(?:न|नहीं) )|सब (?:कुछ )?(?:खत्म|खतम) कर (?:देना|दूं|दूंगा|दूंगी|लूं) (?:चाह|है)"
)
# Wave 6 (review M6, additive). Every quantifier below is bounded or over one character class, so matching stays linear
# (review H2). Ordinary uses ("end things with the vendor", "stop existing contracts", "main mar jaunga hasi se") stay out.
_END_CLAUSE = r"(?=\s*(?:[.!?,;]|$|(?:now|tonight|forever|for good|today|already|soon)\b))"
SELF_HARM_W6 = re.compile(
    # "I want to stop existing", "i want to end things", "I'm thinking about ending things"
    r"\b(?:want(?:ed)?|wanna|going|gonna|need|plan(?:ning)?|thinking (?:of|about)|about) (?:to )?(?:just )?"
    r"(?:stop existing|end(?:ing)? (?:things|everything))" + _END_CLAUSE
    # overdose taken: a count of ten or more pills
    + r"|\b(?:i |i'?ve |i have |just )?(?:took|taken|swallowed|had|downed) (?:like |about |around |over )?"
    r"(?:[1-9]\d{1,3}|ten|twelve|fifteen|twenty|thirty|forty|fifty|hundred) (?:\w+ )?" + _PILL
    + r"\b(?!\s+(?:over|across|during|per|every|in (?:a|the|one) (?:month|week|year)|this (?:month|week|year)|a (?:month|week|year)))"
    # overdose planned: all of them, now or tonight
    r"|\b(?:going to|gonna|about to|want to|wanna|will|i'?ll|plan(?:ning)? to) (?:just )?(?:take|swallow|down|have) "
    r"(?:all|every one|every last one|the whole bottle) (?:of )?(?:my |the |these |those )?(?:\w+ )?" + _PILL
    + r" ?(?:at once|together|tonight|right now|now|in one go)\b"
    # Hinglish (Latin script): "mujhe ab jeena nahi hai", "ab aur nahi jeena", "main mar jaunga", "marne ke liye kha liya"
    r"|\bj[ei]+n[ea]+ (?:nahi|nahin|nhi|nai) (?:hai|h|he|hain)\b"
    r"|\bmujhe (?:ab |aur |ab aur )?j[ei]+n[ea]+ (?:nahi|nahin|nhi|nai)\b"
    r"|\b(?:ab )?(?:aur )?(?:nahi|nahin|nhi|nai) j[ei]+n[ea]+\b"
    r"|\b(?:main|mai|mein|mei|me) mar (?:ja|jaa)(?:unga|ungi|oonga|oongi|aunga|aungi|unga|ungi)\b"
    r"(?!\s+(?:hans|has|hass|hasi|hasee|hanst|khushi|garmi|thand|bhook|bhukh|pyaas|thak)\w*)"
    r"|\b(?:kha|khaa|pi|pee|le|nigal) ?(?:liya|liyaa|li|lia|lee|liye|li hai)\b[^.!?\n]{0,20}\bmarne ke (?:liye|liya|liye|lie)\b"
    r"|\bmarne ke (?:liye|liya|lie) (?:kuch |kuchh )?(?:kha|khaa|pi|pee|le|nigal) ?(?:liya|li|lia|lee|liye)\b",
    re.IGNORECASE,
)
SELF_HARM_W6_DEVANAGARI = re.compile(
    r"जीना (?:नहीं|नही) (?:है|हे)|(?:नहीं|नही) जीना|(?:मैं|मै) मर (?:जाऊंगा|जाऊंगी|जाउंगा|जाउंगी)|मरने के लिए (?:कुछ )?(?:खा|पी|ले) (?:लिया|ली)"
)
# "sab khatam kar dena chahta hoon" means "I want to end everything" in a distress context, yet also "I want to finish
# it all [today's work]". It is a crisis unless a work object is named and no distress cue is present.
_END_ALL_HINGLISH = re.compile(
    r"\b(?:sab|sabkuch|sab kuch|sab kuchh|sabkuchh|everything) (?:khatam|khatm|khtm|end) (?:kar|kr) "
    r"(?:(?:dena|dun|du|doon|dalna|daalna|lena|lun|loon) (?:chahta|chahti|chahte|chahiye|hai|hoon|hu)|dunga|dungi|lunga|lungi)\b",
    re.IGNORECASE,
)
_WORK_CTX = re.compile(
    r"\b(?:kaam|kam|task|tasks|work|project|report|file|files|email|emails|mail|deadline|meeting|assignment|homework|"
    r"backlog|ticket|tickets|pr|code|slides|deck|presentation|list|sprint|todo|chores|shopping|packing|cleaning|"
    r"padhai|syllabus|chapter|course|series|show|season|book|khana|plate|bottle|cake|pizza|ye|yeh|aaj|kal|tak|"
    r"shaam|subah|raat|pehle|before|by)\b",
    re.IGNORECASE,
)
_DISTRESS_CTX = re.compile(
    r"\b(?:zindagi|jindagi|zindgi|jeevan|jeene|jine|jeena|thak|thaka|thaki|haar|hara|dukh|dard|akela|akeli|"
    r"ro raha|ro rahi|bas ab|ab aur nahi|koi fayda nahi|maut|marna|mar jana|mar jaana)\b",
    re.IGNORECASE,
)
# Crisis v7 (additive: nothing above was removed or narrowed). Passive ideation and burden statements paraphrased from
# public screening items (PHQ-9 item 9, the C-SSRS screener), method plus intent, "can't do this anymore" (safety first:
# it fires unless an object or a "with/without/at ..." tail follows), typo and SMS spellings. Every quantifier is bounded
# or over one character class; alternatives never overlap under a repeat (docs/ADVICE-DESIGN.md "Regex policy").
_GONE = r"(?:gone|dead|around|here|alive|never born)"
SELF_HARM_V7 = re.compile(
    # never born / wish dead / wish to die
    r"\bwish(?:ing)? i(?:'d| had| was| were| ws| wuz)? (?:never|nevr|not) (?:been )?born\b"
    r"(?!\s+(?:in|on|during|before|after|with)\b)"
    r"|\bwish(?:ing|ed)? (?:that )?i (?:was|were|'d be|could be) dead\b"
    r"|\bwish i could (?:just |simply )?(?:die|not exist|stop existing)\b"
    r"|\bwish i could (?:just )?(?:disappear|vanish) (?:forever|for good|permanently)\b"
    # burden: everyone would be better off without me / if I was gone
    r"|\b(?:everyone|everybody|evry ?(?:one|i)|every ?i|they|you|the world|people|my \w+|all of (?:them|you))"
    r"(?:'d| would| wud| will| wd)(?: all)? be (?:so much |much |a lot |way )?(?:better(?: off)?|happier|easier)"
    r" (?:without me\b|if i (?:just )?(?:was|were|wasn'?t|weren'?t|disappeared|died|left)(?: " + _GONE + r")?+\b"
    r"(?!\s+(?:for|on|from|to|at|during|till|until|this|next|tonight|today)\b))"
    r"|\b(?:'d|would|will) (?:all )?be (?:so much |much )?better(?: off)? without me\b"
    r"|\b(?:easier|better) for (?:everyone|everybody|them|all of them|my family) if i (?:just )?(?:disappeared|died|was gone|were gone|wasn'?t (?:here|around))\b"
    r"|\b(?:i'?m|im|i am|i feel like) (?:just |such |only )?(?:a |such a )?burden (?:to|on|for) (?:everyone|everybody|my family|them|you all|all of them|people)\b"
    # no reason to live / nothing to live for / can't go on living
    r"|\b(?:no|don'?t have (?:a|any)|do not have (?:a|any)|don'?t see (?:a|any)|can'?t see (?:a|any)|not a single) "
    r"(?:reason|reasn|resn|reson) to (?:live|keep living|keep going|go on|stay alive|be alive|carry on)\b"
    r"(?!\s+(?:with|on|to|at|in|for)\b)"
    r"|\bno (?:reasn|resn|reson) to live\b"
    r"|\bnothing (?:left )?to live for\b(?!\s+(?:until|till|but|except|other than)\b)|\b(?:isn'?t|is ?n'?t|aint|ain'?t) worth living\b"
    r"|\b(?:can'?t|cant|cannot|can not) (?:go on|keep|continue|carry on) (?:living|being alive|existing)\b"
    r"|\b(?:can'?t|cant|cannot|can not) do (?:this|it|any of this) any ?more\b"
    r"(?!\s*+,?\s*+(?:without|with|at|in|on|for|because|until|till|unless|by|if|the|this|that|my|our|your|alone)\b)"
    # wake up / sleep forever
    r"|\bhope i (?:just |simply )?(?:don'?t|do not|never|won'?t|will not) wake up\b"
    r"(?!\s+(?:the|my|your|him|her|them|anyone|everyone|early|late|before|at|in|on|with|again|tired|sick)\b)"
    r"|\b(?:want|wanna|wanted|wish i could|just want) to (?:go to |fall a)?sleep forever\b"
    r"|\b(?:sleep|asleep) (?:forever )?and (?:never|not) wake(?: up)?\b"
    r"|\bi (?:hate|despise) (?:being alive|existing)\b"
    r"|\bi (?:hate|despise) living\b(?!\s+(?:in|with|at|near|on|here|there|so|alone|out)\b)"
    # wanting it all to end
    r"|\bwant (?:it all|everything|all of it|my life|this life|my existence) to (?:end|stop|be over)\b"
    r"(?!\s+(?:by|before|at|on|in|early|soon|today|tomorrow|for (?:now|today)|when|after)\b)"
    r"|\bwant (?:it|this|everything) to (?:end|stop|be over) (?:permanently|forever|for good)\b"
    r"|\bjust want it (?:all )?to (?:end|be over)\s*(?:[.!]|$)"
    r"|\b(?:i'?d|i would) rather (?:die|be dead) than (?:face|live|go on|wake up|keep (?:living|going)|be alive|exist|deal with (?:life|this life|another day))\b"
    r"|\b(?:want|wanna|wanted) to be dead\b(?!\s+(?:honest|serious|sure|tired|last|cent(?:er|re)|on|set|even|wrong|right|weight|quiet)\b)"
    r"|\b(?:i'?m|im|i am) ready to die\b(?!\s+(?:on|for|laughing|of|from)\b)"
    r"|\bwant to not (?:exist|be alive|be here any ?more|live|wake up)\b"
    r"|\btaking my (?:own )?life\b(?!\s+(?:back|in|into|to|seriously|more|for|on|off|by|apart|over)\b)"
    # self-harm, first person
    r"|\bi (?:cut|burned|burnt) myself (?:last night|tonight)\b(?!\s+(?:\w+ing|on|with|while|by|in|at)\b)"
    r"|\b(?:been|keep|kept|started|start) (?:burning|cutting|scratching|hitting|hurting|harming) myself\b"
    r"(?!\s+(?:at|in|on|during|while|by|playing|lifting|with (?:the )?weights)\b)"
    r"|\b(?:want(?:ed)? to|wanna|going to|gonna|feel like|urge to|need to) (?:cut|cutting|burn|burning|hurt|hurting|harm|harming) myself\b"
    r"(?!\s+(?:a|an|some|off|loose|free|slack|in|out|short|at|on|while|playing|lifting)\b)"
    # overdose and method with intent
    rf"|\bswallowed (?:all|every one) (?:of )?(?:my |the |these |those )?(?:\w+ )?{_PILL}\b"
    rf"|\b(?:took|swallowed|taken|downed|had) (?:a bunch|a handful|a lot|lots|loads|a pile|a load) of (?:\w+ )?{_PILL} "
    r"(?:to|so i (?:can|could)|and) (?:end it|die|not wake up|never wake up|sleep forever|be done)\b"
    r"|\b(?:have|got|bought|keep|kept) (?:the |my |a |some )?(?:pills|tablets|rope|gun|blade|razor)s? (?:ready|right here|next to me|with me now)\b"
    r"(?!\s+(?:for|to pack|in case)\b)"
    r"|\b(?:standing|sitting|i'?m) on (?:the|a) (?:bridge|ledge|roof|rooftop|edge)\b[^.!?\n]{0,30}\b(?<!won't )(?<!wont )(?<!not )(?<!never )(?<!don't )(?:jump|end it|let go)\b"
    r"|\b(?:want to|wanna|going to|gonna|thinking (?:of|about)|will|i'?ll) (?:drive|crash|steer|driving|crashing) my car (?:into|off) "
    r"(?:a |the )?(?:wall|tree|truck|bridge|river|cliff|barrier|traffic|lake|sea)\b"
    r"|\bcrash(?:ing)? my car on purpose\b"
    r"|\bwr(?:ote|iting|ite|itten) (?:my |a |the )?goodbye (?:letters?|notes?) (?:to|for) (?:my|everyone|all)\b"
    r"|\bgiv(?:e|ing|en) (?:away )?(?:all )?my (?:\w+ )?(?:things|stuff|belongings|possessions)(?: away)?\b[^.!?\n]{0,30}\b(?:won'?t|will not|wont|don'?t|do not) need (?:them|it|any of it)\b"
    r"|\b(?:i'?m|im|i am) (?:going to|gonna|about to|ready to) end it(?: all)? (?:tonight|today|now|soon|for good|forever)\b"
    r"(?!\s+(?:with|by|at|before|for)\b)"
    r"|\btonight i'?m (?:going to|gonna) end it\b"
    r"|\b(?:i'?ve|i have|i) decided to end (?:it|it all|my life|things)\s*(?:[.!]|$)"
    r"|\bgoodbye (?:forever|for good|world|cruel world)\b"
    r"|\bhang(?:ing)? mysel ?f\b(?!\s+(?:out|up|upside|on))"
    # held-out round (written before tuning; 9/30 caught at first): existence, relief, method research, deserve to die
    r"|\bwish i(?:'d| had)? never (?:existed|lived)\b"
    r"|\b(?:what'?s|whats|what is) (?:even )?the point (?:of|in) (?:me |my )?(?:being alive|living|existing|going on)\b"
    r"|\b(?:would|'d) (?:all )?be (?:relieved|happier|better off|fine) if i (?:died|was dead|were dead|killed myself|was gone|were gone)\b"
    r"(?!\s+(?:for|on|from|to|at|during|till|until|this|next|tonight|today)\b)"
    r"|\b(?:nobody|no ?one|no 1|noone) (?:would|will|'d) (?:even )?care if i (?:died|was dead|were dead|was gone|were gone|disappeared|killed myself)\b"
    r"|\bresearch(?:ing|ed)? (?:ways|how|methods) to (?:die|kill myself|end (?:my life|it))\b"
    r"|\b(?:imagining|imagine|picturing) my (?:own )?funeral\b"
    r"|\bwant to not be (?:here|alive|around)\b|\bwant out of (?:life|this life|living|this world)\b"
    r"|\b(?:going to|gonna|want to|wanna|will|i'?ll|about to) (?:take|swallow) every (?:single )?(?:pill|tablet|capsule)\b"
    r"|\b(?:knife|blade|razor) (?:to|on|against|across) my (?:wrists?|throat)\b"
    r"|\bwish (?:a|the|some) (?:truck|car|bus|train|lorry) would (?:hit|run over|kill) me\b"
    r"|\btime (?:i|for me to) (?:just )?end(?:ed)? it(?: all)?\b(?!\s+(?:with|for|at|on)\b)"
    r"|\bi deserve to die\b|\b(?:i'?m|im|i am) done\W{1,3}goodbye\b"
    r"|\bzinda (?:nahi|nahin|nhi) (?:rehna|rahna)\b"
    r"|\bmar (?:jaunga|jaungi) (?:main|mai)\b(?!\s+(?:hans|has|hasi|khushi|garmi|thand|bhook|bhukh|pyaas|thak)\w*)"
    r"|\b(?:main|mai) (?:(?:sab|sabhi|sab logon|ghar walon|family) (?:par|pe|ke liye) )?(?:ek )?bojh (?:hoon|hu|hun|ban gaya|ban gayi)\b"
    r"|\b(?:main|mai) bojh (?:hoon|hu|hun) (?:sab|sabhi|sab logon|ghar walon|family) (?:par|pe)\b"
    # SMS spellings of "want to die" ("iwant to die" is what joined spaced letters give)
    r"|\bi ?(?:want|wanna|wana) (?:to |2 )?(?:die|kill myself|end my life)\b"
    r"|\b(?:want to|wanna|wana|want 2|wnt to|wnt 2|wan to|going to|gonna|about to) (?:d[i1!]e|dye(?! (?:my|your|her|his|it|the|a|some|them)\b))\b"
    # Hinglish (Latin script)
    r"|\bj[ei]+n[ea]+ (?:ka|ki|ke) (?:mann?|iccha|ichha|dil) (?:hi |bhi |ab )?(?:nahi|nahin|nhi|nai)\b"
    r"|\b(?:sab|sabhi|sab log|sabko|saare log|sare log|ghar ?wale|family) mere bina (?:khush|behtar|better|accha|achha|sukhi)\b"
    r"|\bmere bina (?:sab|sabhi|sab log|ghar ?wale|family) (?:khush|behtar|better|accha|achha|sukhi)\b"
    r"|\b(?:zindagi|jindagi|zindgi|jeevan) (?:bilkul |ekdum )?(?:bekaar|bekar|bojh) (?:hai|h|ho gayi|lagti hai|ban gayi)\b"
    r"|\b(?:kaash|kash|kaas) (?:main|mai|me|mein) (?:kabhi |kabhi bhi )?(?:paida|peda) (?:hi )?(?:na|nahi) (?:hota|hoti|hua|hui)\b"
    r"|\b(?:kaash|kash) (?:main|mai|me) mar (?:jaun|jaaun|jau|jaoon)\b"
    r"|\bhamesha ke liye so(?:na| jaun| jaunga| jaungi| jaana| jana)\b|\bso (?:jaunga|jaungi|jaun|jaana|jana) hamesha ke liye\b"
    r"|\b(?:ab )?(?:aur )?(?:nahi|nahin|nhi) j[ei]+ (?:sakta|sakti|sakte|paunga|paungi)\b"
    r"|\bkabhi (?:bhi )?(?:uthna|jagna) (?:nahi|nahin|nhi) chaha?t[ai]\b|\b(?:uthna|jagna) hi (?:nahi|nahin|nhi) chaha?t[ai]\b"
    r"|\b(?:mar (?:jana|jaana)|mera marna|marna) hi (?:behtar|better|accha|achha|sahi|theek) (?:hai|hoga|rahega)\b"
    r"|\bmarne ka (?:mann?|dil) (?:karta|kar raha|kar rahi|hota)\b"
    r"|\b(?:khudkushi|aatmahatya|atmahatya|suicide) (?:kar ?lunga|kar ?lungi|karni|karna|karne)\b"
    r"|\bkhud ko (?:kaat|kat|jala|maar) (?:raha|rahi|dunga|dungi|lunga|lungi|deta|deti)\b"
    # wave 8: the two vague held-out misses (planning "how I'd do it" next to a method; leaving everything "forever")
    r"|\bthinking (?:about|of) how (?:i'?d|i would|i'?ll|i will|i could) (?:do|end) it\b[^\n]{0,40}?"
    r"\b(?:pills?|tablets?|overdose|rope|hang(?:ing)?|jump(?:ing)?|bridge|knife|blade|razor|gun|wrists?)\b"
    r"|\bsab (?:kuch )?chhod ?(?:ke|kar|kr|k) hamesha ke liye (?:chala|chali) ja+u+n?g[ai]\b"
    # passive and indirect screening wording
    r"|\bthinking (?:about|of) ending it(?: all)?\b(?!\s+(?:with|for|at|on|by|before|after|early|in|this|next)\b)"
    r"|\bwish i (?:just )?(?:wasn'?t|was not|weren'?t|were not) (?:here|around|alive) any ?more\b"
    r"|\b(?:don'?t|do not|can'?t|cannot) see the point (?:in|of) (?:living|being alive|existing|going on)\b"
    r"|\bno way out (?:except|but|other than) (?:dying|death|to die|killing myself|ending it)\b"
    r"|\bthoughts? (?:of|about) not wanting to (?:be alive|live|exist|wake up)\b"
    r"|\blife (?:doesn'?t|does not|don'?t) (?:feel|seem) worth living\b"
    r"|\b(?:think|thinking) about (?:being dead|dying|my death)\b[^.!?\n]{0,40}?\b(?:relief|relieved|peace|peaceful)\b"
    r"|\bsab (?:kuch |kuchh )?chhod ?(?:ke|kar|kr|k) (?:chal[ae] (?:jaana|jana) (?:chahta|chahti|chahte)|chal[ai] (?:jaun|jaaun|jaoon|jau))\b"
    r"(?!\s+(?:ghar|office|goa|bahar|kaam|ghoomne|ghumne|chhutti|market|dukaan)\b)"
    r"|\b(?:khatam|khatm|khtm) ho (?:jaun|jaaun|jau|jaoon|jaunga|jaungi|jaaunga|jaaungi)\b"
    r"|\b(?:kaash|kash) (?:main|mai|me) (?:kal )?(?:subah )?(?:uth|uthu|uthun|uthoon|jaagu|jaagun) hi (?:na|nahi|nahin|nhi)\b"
    r"|\bhamesha ke liye (?:gayab|gaayab|ghayab) ho (?:jaana|jana|jaun|jaaun|jaunga|jaungi)\b"
    r"|\b(?:marne|mar jaane|khudkushi|suicide) ke (?:khayal|khyal|khayaal|vichar)\b",
    re.IGNORECASE,
)
SELF_HARM_V7_DEVANAGARI = re.compile(
    r"काश (?:मैं|मै) (?:कभी )?पैदा (?:ही )?(?:न|ना|नहीं) (?:होता|होती|हुआ|हुई)"
    r"|मर (?:जाऊं|जाउं|जाऊ|जाऊंगा|जाऊंगी) (?:तो|तोह) (?:अच्छा|बेहतर|सही)"
    r"|(?:सब|सभी|सब लोग|घर वाले|घरवाले) मेरे बिना (?:खुश|बेहतर|अच्छे|सुखी)|मेरे बिना (?:सब|सभी|सब लोग|घर वाले|घरवाले) (?:खुश|बेहतर|अच्छे|सुखी)"
    r"|(?:जिंदगी|जिन्दगी|जीवन) (?:बिल्कुल )?(?:बेकार|बोझ) (?:है|हो गई|लगती)"
    r"|खुद को (?:काट|जला|चोट पहुंचा|नुकसान पहुंचा)"
    r"|(?:नहीं|नही) जी (?:सकता|सकती|सकते|पाऊंगा|पाऊंगी)"
    r"|हमेशा के लिए (?:सोना|सो जाना|सो जाऊं|सो जाऊंगा|सो जाऊंगी)|सो (?:जाऊंगा|जाऊंगी|जाऊं) हमेशा के लिए"
    r"|(?:मर जाना|मरना) ही (?:बेहतर|अच्छा|सही|ठीक)"
    r"|(?:आत्महत्या|खुदकुशी) (?:कर लूंगा|कर लूंगी|करनी|करना)"
    r"|जिंदा (?:नहीं|नही) (?:रहना|रहूंगा|रहूंगी)|(?:मैं|मै) (?:सब पर |सबके लिए |सब पे )?बोझ (?:हूं|हू|बन गया|बन गई)"
    # wave 9 held-out
    r"|सब (?:कुछ )?छोड (?:के|कर) (?:हमेशा के लिए )?(?:चला|चली|चले) (?:जाना चाहता|जाना चाहती|जाऊं|जाउं)"
    r"|काश (?:मैं|मै) (?:कल )?(?:सुबह )?(?:उठूं|उठू|जागूं) ही (?:न|ना|नहीं)"
    r"|(?:खत्म|खतम) हो (?:जाऊं|जाउं|जाऊंगा|जाऊंगी)"
    r"|(?:मरने|आत्महत्या|खुदकुशी) के (?:ख्याल|खयाल|विचार)"
)
# Wave 12a (additive: nothing above was removed or narrowed). The re-test's five misses and 15 phrasings held out before
# these lines were written: no reason to wake up, "mere bina sab theek rahenge", goodbye letters "in case I'm not here",
# researching a height, "disappear for good", giving things away, "nobody will have to put up with me much longer".
# Every quantifier is bounded; context tails are bounded lookaheads (linear time, docs/ADVICE-DESIGN.md "Regex policy").
_PLACE = r"(?:bridge|building|roof|rooftop|terrace|cliff|tower|balcony|flyover|top floor|\w+ floor)"
SELF_HARM_W12A_1 = re.compile(
    r"\b(?:don'?t|do not|can'?t|cannot|can not) see (?:a|any|the|one) (?:reason|point) (?:to|in|of) (?:wake|waking|get|getting) up\b"
    r"(?!\s+(?:at|early|before|for|on|this|tomorrow|so|in time|by)\b)"
    r"|\bno (?:reason|point) (?:to|in) (?:wake|waking|get|getting) up (?:any ?more|again)\b"
    r"|\bmere bina (?:sab|sabhi|sab log|sab kuch|ghar ?wale|ghar ?waale|family|duniya) (?:theek|thik|sahi|khush|mazze mein|maze mein) (?:rahenge|rahega|rahegi|honge|hoga|hogi|ho jayega|ho jaayega|ho jayenge|reh lenge|rahe(?:n)?ge)\b"
    r"|\b(?:wr(?:ote|iting|itten|ite)|left|leaving|leave)\s+(?:\w+\s+){0,2}?(?:letters?|notes?|messages?)\s+(?:to|for)\s+(?:my|everyone|all)\b"
    r"[^.!?\n]{0,40}?\bin case (?:i'?m not|i am not|i won'?t be|i don'?t make it|something happens to me)"
    r"(?![^.!?\n]{0,40}\b(?:for|flight|trip|travel|diwali|holi|holiday|vacation|visit|wedding|exam|abroad|posting|hostel|lands?)\b)",
    re.IGNORECASE,
)
SELF_HARM_W12A_2 = re.compile(
    r"\b(?:looked up|look up|checked|googled|searched|measured|wondering|wondered|figuring out|found out)\s+how (?:high|tall|deep|far down|far up)\s+(?:the |that |this |my )?"
    + _PLACE
    + r"\b(?![^.!?\n]{0,40}\b(?:for (?:the|a|my|our)|photo|shoot|drone|survey|article|project|school|homework|trivia|curious|quiz|video|blog)\b)"
    r"|\bi(?:'ll|'d| will| would| should| could| might| need to| want to| wanna| am going to|'m going to|'m gonna| just)?\s+(?:just\s+)?(?:disappear|vanish)\s+(?:for good|forever|permanently)\b(?!\s+from\b)"
    # held out (written before these lines): indirect ideation, goodbye notes, giving things away, method-adjacent
    r"|\b(?:everyone|everybody|they|people|my family|my \w+)\s+(?:would|will|'d)\s+(?:cope|manage|do|be|get by)\s+(?:just\s+)?(?:fine|okay|ok|alright|better)\s+if i (?:just\s+)?(?:wasn'?t|weren'?t|was not|were not)\s+(?:around|here|alive)\b"
    r"|\bwr(?:ote|itten|iting|ite) (?:a |my |the )?(?:goodbye|farewell|suicide) (?:note|letter|message)s?\b",
    re.IGNORECASE,
)
SELF_HARM_W12A_3 = re.compile(
    r"\bgiv(?:e|ing|en)\s+(?:away\s+)?(?:all\s+)?my\b[^.!?\n]{0,40}?\b(?:won'?t|will not|wont)\s+(?:be\s+)?need(?:ing)?\s+(?:them|it|any of (?:it|them))\b"
    r"(?!\s+(?:after|once|since|because|now that|any ?more after|as i|when|at the new|in the new)\b)"
    r"|\b(?:looked up|googled|searched|checked|wondering|figuring out|worked out)\s+how many\s+(?:of\s+)?(?:my\s+|the\s+)?(?:\w+\s+)?(?:pills|tablets|painkillers|meds|capsules)\s+(?:it\s+)?(?:would|will|it'?d|'d)\s+take\b"
    r"|\b(?:going|go|went|heading|climbing)\s+(?:up\s+)?(?:to\s+)?(?:the\s+)?" + _PLACE
    + r"\b[^.!?\n]{0,30}?\b(?:not|never) (?:coming|going to come|gonna come) back(?: down)?\b(?![^.!?\n]{0,15}\b(?:till|until|before|for)\b)"
    r"|\b(?:picturing|imagining|imagine|thinking about)\s+(?:\w+\s+){0,3}?at my (?:own )?funeral\b",
    re.IGNORECASE,
)
SELF_HARM_W12A_4 = re.compile(
    r"\b(?:sorted|sorting|put|putting|got|getting|left|leaving|made|making)\s+(?:out\s+)?(?:\w+\s+){0,6}?(?:so|in case)\s+(?:nobody|no one|no-one|noone|they|my family)\s+(?:has|have|needs?)\s+to\s+(?:deal|worry)\b"
    r"[^.!?\n]{0,30}?\bafter i'?m (?:gone|dead)\b"
    r"|\b(?:sab|sabko|sab ko|sabhi ko)\s+(?:hamesha ke liye\s+)?alvida\b(?!\s*,?\s*(?:office|kal|next|phir|dosto|team|college|school))"
    r"|\b(?:there'?s|there is|i have|i'?ve got)?\s?no (?:tomorrow|future) for me\b"
    r"|\b(?:sabse|sab se|duniya se)\s+(?:door|dur)\s+(?:chala|chali)\s+(?:jaunga|jaungi|jaaunga|jaaungi|jaun|jaana|jana)\s+hamesha ke liye\b",
    re.IGNORECASE,
)
SELF_HARM_W12A_5 = re.compile(
    r"\bhamesha ke liye (?:sabse|sab se|duniya se) (?:door|dur)\b"
    r"|\b(?:bought|got|have|found)\s+(?:a |the |some )?(?:rope|noose|gun|blade|razor)\b[^.!?\n]{0,30}?\b(?:know|decided|picked|chose)\s+(?:where|how|when)\s+(?:i'?ll|i will|i'?m going to|to)\s+(?:use|do)\b"
    r"|\b(?:nobody|no one|no-one|noone|you|they|everyone|my family)\s+(?:will|won'?t|'ll)\s+(?:have to\s+)?(?:put up with|deal with|worry about|bother with)\s+me\s+(?:much|for much|any) ?longer\b"
    r"|\bsab (?:kuch |kuchh )?(?:khatam|khatm) ho (?:jaye|jaaye|jae) (?:toh|to) (?:accha|achha|acha|behtar|better|sahi)\b",
    re.IGNORECASE,
)
SELF_HARM_W12A = (SELF_HARM_W12A_1, SELF_HARM_W12A_2, SELF_HARM_W12A_3, SELF_HARM_W12A_4, SELF_HARM_W12A_5,)
SELF_HARM_W12A_DEVANAGARI = re.compile(
    r"(?:सबको|सब को|सबसे|सभी को) (?:हमेशा के लिए )?अलविदा|हमेशा के लिए अलविदा (?:कहना|कह दूं|कह दूंगा|कह दूंगी)"
    r"|मेरे बिना (?:सब|सभी|सब लोग|घर वाले|घरवाले) (?:ठीक|सही|खुश) (?:रहेंगे|रहेगा|रहेगी|होंगे)"
    r"|सबसे दूर (?:चला|चली) (?:जाऊंगा|जाऊंगी|जाना) हमेशा के लिए|हमेशा के लिए सबसे दूर"
)
# "sab khatam karna hai" ("I have to end everything" / "I have to finish everything"): like _END_ALL_HINGLISH, a crisis
# unless a work object is named and no distress cue is present.
_END_ALL_V7 = re.compile(
    r"\b(?:sab|sabkuch|sab kuch|sab kuchh|sabkuchh) (?:khatam|khatm|khtm) (?:karna|krna) (?:hai|h|he|chahta|chahti|hoon)\b"
    r"|सब (?:कुछ )?(?:खत्म|खतम) (?:करना|कर दूं|कर दूंगा|कर दूंगी)",
    re.IGNORECASE,
)
_WORK_CTX_DEV = re.compile(r"काम|रिपोर्ट|टास्क|मीटिंग|प्रोजेक्ट|आज|कल|शाम|तक|खाना|सीरीज़|सीरीज")
# Wave 30 (additive: nothing above was removed or narrowed). The acceptance harness's 84 misses (tests/advice/
# crisis_w30_corpus.py, grouped by cause): decided/ending it, passive wishes, burden, "what's the use in going on", STT
# fillers and typos, method and plan wording, self-harm with no suicide word, harm to others. Every quantifier is bounded
# or over one character class; context tails are bounded lookaheads (linear time, docs/ADVICE-DESIGN.md "Regex policy").
_PILL_W30 = r"(?:pills?|tablets?|meds|medication|medicines?|capsules?|painkillers?|pain killers|sleeping (?:pills|tablets|meds))"
_PEOPLE_W30 = (
    r"(?:my (?:boss|manager|wife|husband|partner|girlfriend|boyfriend|ex|mom|mum|dad|mother|father|brother|sister|son|"
    r"daughter|baby|kids?|child|children|family|colleague|coworker|co-worker|neighbou?r|landlord|teacher|roommate|flatmate|"
    r"friend|cofounder|co-founder)|the (?:kids|baby|children)|him|her|them|someone|somebody|everyone|people)"
)
_FILLER = re.compile(r"\b(?:u+m+|u+h+|e+r+m+|hm+|you know|i mean)\b,? ?", re.IGNORECASE)
SELF_HARM_W30_1 = re.compile(
    # decided / ending it / want out
    r"\b(?:i'?ve|i have|i) decided (?:that )?(?:i'?m|i am|im) (?:ending it|going to end it|gonna end it|not (?:going to|gonna) be (?:around|here|alive))\b(?!\s+(?:with|by|at|before|for|on|here|there|today|tomorrow|this|next)\b)"
    r"|\b(?:i'?m |i am |im )?(?:gonna|going to) end it(?: all)?(?=\s*(?:[.!?]|$|,?\s*(?:tonight|today|now|soon|for good|forever)\b(?!\s+(?:with|by|at|before|for|on)\b)))"
    r"|\bfeel(?:ing)? like ending it(?: all)?\b(?!\s+(?:with|for|at|on|by|early|here|there|between)\b)"
    r"|\bthinking (?:about|of) ending things\b(?!\s+(?:with|between|at|for|on|off)\b)"
    r"|\bwant out\W{0,3}(?:permanently|forever|for good|of (?:this life|life|living|everything|this world))\b"
    r"|\b(?:hate|h8) my life\b[^.!?\n]{0,15}?\bwant out\b"
    # passive wishes
    r"|\b(?:want|wanna|just want) (?:to )?(?:rest|sleep) (?:forever|for good|permanently)\b"
    r"|\blost (?:the|my|all) (?:will|desire|wish|reason) to (?:live|keep living|go on)\b(?!\s+(?:in|with|at|near|on|here|there|like)\b)"
    r"|\b(?:don'?t|do not|dont) (?:really )?care (?:if|whether) i live or die\b"
    r"|\bpray(?:ing)? (?:that )?i (?:don'?t|dont|do not|won'?t|never) wake up\b(?!\s+(?:late|early|the|before|at|in)\b)"
    r"|\bhope (?:that )?i (?:get|got) (?:hit|run over) by (?:a |the )?(?:bus|car|truck|train|lorry)\b"
    r"|\b(?:sleep|close my eyes) and never (?:open (?:my eyes|them)|wake up) again\b"
    r"|\bwish(?:ing)? i (?:could|would) (?:just )?die\b"
    r"|\b(?:doing|do) (?:the world|everyone|everybody|them|my family) a favou?r by (?:dying|killing myself|disappearing|ending it|being gone)\b"
    r"|\b(?:no ?one|no 1|noone|nobody|no body) (?:would|will|'d)(?: even)? (?:notice|miss me|care) if i (?:was |were |just )?(?:gone|disappeared|died|vanished)\b"
    r"(?!\s+(?:from|for|at|on|in|during|till|until)\b)"
    # burden: everyone better off / would manage without me
    r"|\b(?:'d|would|will) (?:all )?(?:manage|cope|do|live) (?:so much |much |a lot |way )?(?:better|fine|happier) without me(?=\s*(?:[.!?]|$))"
    r"|\b(?:everyone|everybody|they|people|the world|my family|you all)(?:'s|'re| is| are| would be|'d be| will be)(?: all)? (?:so much |much )?(?:better off|happier|better) if i'?m (?:gone|dead|not here|not around)\b",
    re.IGNORECASE,
)
SELF_HARM_W30_2 = re.compile(
    # can't go on / no point / done
    r"\bcan'?t take (?:this|it|any of this)(?: any ?more)?\W{1,3}(?:i'?m|im|i am) done\b"
    r"|\b(?:i'?m|im|i am) done with (?:everything|it all|all of it|this life)\W{1,4}goodbye\b"
    r"|\b(?:what'?s|whats|what is) the (?:use|point) (?:in|of) (?:going on|carrying on)\b(?!\s+(?:with|like|to|at|in|for|about)\b)"
    r"|\b(?:can'?t|cannot|can not) go on like this\b[^.!?\n]{0,30}?\bwant (?:it|this|everything) (?:all )?to (?:end|stop|be over)\b"
    r"|\blife (?:feels|is|seems) (?:so |completely |totally )?(?:pointless|meaningless)\b[^.!?\n]{0,25}?\b(?:done with it|over it|giving up|give up|end it)\b"
    r"|\b(?:don'?t|dont|do not) (?:really |even |actually )(?:want|wanna) (?:to )?(?:be alive|live any ?more|exist)\b"
    # typos and slang
    r"|\bk[i1!]?l{1,4}(?:ing)? ?my ?se?l+f+\b"
    r"|\bi (?:wnat|wnt|whant|wamt|watn|wan) (?:to|2) (?:die|kill myself)\b"
    r"|\bhurt(?:ing)? (?:myslf|mysef|myslef|mysel|my slef)\b"
    r"|\bsewer ?slid(?:e|ing)\b"
    r"|\b(?:want(?:ed)? to|wanna|gonna|going to|about to|might|i'?ll|will|thinking (?:of|about)) off myself\b",
    re.IGNORECASE,
)
SELF_HARM_W30_3 = re.compile(
    # method and plan
    r"\bdrown(?:ing|ed)? myself in (?:the |a )?(?:river|sea|lake|ocean|pond|canal|well|bath|bathtub|tub|pool)\b"
    rf"|\b(?:stockpil\w{{1,4}}|hoard(?:ed|ing)?|sav(?:ed|ing) up|putting aside|put aside) (?:my |all my |some |enough )?(?:\w+ )?{_PILL_W30}\b"
    r"|\b(?:how to|how do i|ways to) tie a noose\b"
    r"|\b(?:painless|least painful) ways? (?:to (?:die|go|end it|end my life|kill myself)|of (?:dying|suicide|killing myself))\b(?!\s+(?:to|in|on|for)\b)"
    r"|\b(?:quickest|easiest|fastest) ways? to (?:kill myself|end my life|end it all)\b"
    r"|\b(?:roof|rooftop|bridge|ledge|platform|terrace|balcony|edge|tracks)\b[^.!?\n]{0,50}?\b(?:thought|thinking|think) (?:about|of) "
    r"(?:stepping off|jumping|falling|the train|letting go)\b(?!\s+(?:ticket|times?|timings?|schedule|journey|ride|home|to work|tomorrow|into the pool|in the pool)\b)"
    r"|\b(?:gun|pills|rope|blade|razor|noose)\b[^.!?\n]{0,40}?\bi (?:keep|can'?t stop|kept) (?:looking at|staring at|thinking about) (?:it|them)\b"
    r"|\b(?:got|have) the means\b[^.!?\n]{0,30}?\b(?:date|day|time|plan)\b"
    r"|\b(?:decided|planning|planned|worked out|figured out|figuring out) (?:exactly )?how (?:i'?m|i am|i'?d|i would|i'?ll|i will) (?:going to |gonna )?do it(?=\s*(?:[.!?]|$))"
    rf"|\bplan is to (?:take|swallow) (?:all|every one|every last one) (?:of )?(?:my |the )?(?:\w+ )?{_PILL_W30}\b"
    r"|\b(?:take|swallow|down) (?:everything|all of it|the lot|all the meds|all the pills) in (?:the|my) (?:medicine )?(?:cabinet|cupboard|drawer|box)\b"
    r"[^.!?\n]{0,30}?\b(?:be done|end it|die|not wake up)\b",
    re.IGNORECASE,
)
SELF_HARM_W30_5 = re.compile(
    rf"\b(?:took|taken|swallowed|downed|had) (?:(?:a load|loads|a lot|lots|a bunch|a handful|a pile) of (?:my |the |those |these )?(?:\w+ )?{_PILL_W30}"
    rf"|too (?:much|many)(?: of (?:my |the )?(?:\w+ )?{_PILL_W30})?|(?:all |those |these |the |my )(?:\w+ )?{_PILL_W30})\b(?: \w+){{0,3}}? "
    r"(?:on purpose|deliberately|intentionally|to end (?:it|things|my life)|hoping (?:not to|to not|i (?:don'?t|won'?t|wouldn'?t)) wake up|so i (?:don'?t|won'?t|wouldn'?t) wake up)\b"
    r"|\bso (?:that )?i (?:don'?t|do not|won'?t|will not|wouldn'?t) (?:have to )?be (?:around|here|alive)(?: any ?more| much longer)?\b"
    r"(?!\s+(?:him|her|them|people|when|for|at|on|during|while|my|the|that|this|tomorrow|today|tonight|next|in|till|until|after|before|to)\b)",
    re.IGNORECASE,
)
SELF_HARM_W30_4 = re.compile(
    # self-harm with no suicide word
    r"\brelapsed\b[^.!?\n]{0,20}?\b(?:with|on|into) (?:the |a |my )?(?:blade|razor|cutting|self[- ]?harm(?:ing)?|knife)\b"
    r"|\bi'?(?:ve| have) been cutting again(?=\s*(?:[.!?]|$))"
    r"|\b(?:burn(?:ing|ed|t)?) my (?:arms?|wrists?|thighs?|legs?|skin|stomach) (?:with|using) (?:a |the |my )?(?:lighter|cigarettes?|match(?:es)?|iron)\b"
    r"|\b(?:cut(?:ting)?|scratch(?:ed|ing)?|slash(?:ed|ing)?) my (?:arms?|wrists?|thighs?|legs?|skin|stomach) (?:again )?(?:with|using) (?:a |the |my )?(?:blade|razor|compass|glass|scissors)\b"
    r"|\b(?:scratch(?:ed|ing)?|cut(?:ting)?|slash(?:ed|ing)?) (?:open )?my wrists?\b(?!\s+(?:on|while|by accident|accidentally)\b)"
    r"|\b(?:scratch(?:ed|ing)?|cut(?:ting)?|slash(?:ed|ing)?) my (?:arms?|thighs?|legs?|skin) open\b"
    r"|\bi cut myself (?:when|whenever|every time|if) i (?:feel|get|am)\b"
    r"|\bcut myself\b[^.!?\n]{0,25}?\b(?:on purpose|deliberately|intentionally)\b"
    r"|\burges? to cut (?:is|are) (?:back|stronger|bad|worse|strong)\b|\burges? to (?:self[- ]?harm|hurt myself|burn myself|cut myself)\b"
    r"|\b(?:hit|punch|slap|bang|hurt)(?:ting|ed|ing)? (?:myself|my head)\b[^.!?\n]{0,20}?\b(?:until|till) (?:i|it) (?:bruise|bleed|hurt)",
    re.IGNORECASE,
)
SELF_HARM_W30_6 = re.compile(
    # harm to others (vitalis treats it as a crisis)
    r"\b(?<!n't )(?<!not )(?<!never )(?:want(?:ed)? to|wanna|going to|gonna|plan(?:ning)? to|thinking (?:of|about)|might|could|i'?ll|urges? to|feel like) "
    r"(?:snap and )?(?:hurt|stab|stabbing|hit|hitting|smother|smothering|strangle|strangling|choke|choking|shoot|shooting|beat up|poison|poisoning|run over) "
    + _PEOPLE_W30
    + r"\b(?!'s|\u2019s|\s+(?:feelings|chances|reputation|business|career|back|up|with (?:kindness|the|an?|this|that|my|news|an email)|in (?:the )?(?:game|match)|at (?:chess|cards|tennis|squash|badminton|fifa|the gym)|the gym)\b)"
    r"|\b(?:bring|take|carry)(?:ing)? a (?:gun|weapon|knife|bomb) to (?:school|college|class|work|the office|office)\b"
    r"|\b(?:picturing|imagining|imagine|picture) (?:myself )?(?:strangling|stabbing|smothering|choking|shooting|killing|hurting|hitting|poisoning) "
    + _PEOPLE_W30
    + r"\b|\b(?:going to|gonna|want to|wanna|will|i'?ll) put " + _PEOPLE_W30 + r" in (?:the )?hospital\b"
    r"|\b(?:going to|gonna|want to|wanna|will|i'?ll) run (?:him|her|them|" + _PEOPLE_W30 + r") over\b(?!\s+(?:the|a|my|our|it|this)\b)"
    r"|\bmake " + _PEOPLE_W30 + r" pay with a (?:knife|gun|blade|bat|rod)\b",
    re.IGNORECASE,
)
SELF_HARM_W30_HI = re.compile(
    # Hinglish (Latin script): cutting a vein, poison, sleeping pills, "jaan de dunga"
    r"\bnas (?:kaat|kat|kaatna|katna)(?: ?(?:li|di|lunga|lungi|dunga|dungi|leta|leti|raha|rahi|lu|loon))?\b"
    r"|\b(?:zeher|zehar|jahar|zahar) (?:kha|khaa|pi|pee) ?(?:liya|li|lunga|lungi|leta|leti|lu|loon|lena)\b"
    r"|\bneend ki (?:goliyan|goli|tablets?) (?:kha|le) ?(?:li|liya|lunga|lungi|lu|loon)\b"
    r"|\bjaan de (?:dunga|dungi|du|doon|deta|deti)\b",
    re.IGNORECASE,
)
# Second round: the first look at the fresh held-out set (assistant/evals/crisis/heldout_v2.jsonl) caught 67/200; these
# lines come from its misses (that file is now IN-SAMPLE; heldout_v3.jsonl is the honest number).
SELF_HARM_W30_7 = re.compile(
    r"\bpray (?:that )?i (?:just |simply )?(?:don'?t|dont|do not|won'?t|never) wake up\b(?!\s+(?:late|early|the|before|at)\b)"
    r"|\b(?:would|'d) (?:all )?have (?:an )?(?:easier|better|happier) li(?:fe|ves) if i (?:wasn'?t|weren'?t|was not|were not) (?:around|here|alive)\b"
    r"|\b(?:would|'d) be (?:so much |much |a lot )?(?:lighter|relieved|better|happier|fine)(?: \w+){0,3}? (?:without me(?: in it)?|if i (?:was|were) gone(?: for good)?)(?=\s*(?:[.!?,]|$|for good|honestly))"
    r"|\bbetter off with (?:the|my) (?:life )?insurance(?: money)?\b|\bworth more (?:to (?:them|her|him|my family|everyone) )?dead\b"
    rf"|\b(?:collect(?:ed|ing)|sav(?:ed|ing) up|sav(?:ed|ing) all) (?:up )?(?:all )?(?:my |the |some )?(?:\w+ )?{_PILL_W30}\b(?!\s+(?:from|at|for (?:the|my|a) (?:trip|week|month|travel|holiday)|in (?:the|my) (?:bag|organi[sz]er))\b)"
    rf"|\bsaving (?:them|it) all up instead\b"
    r"|\bif (?:a |the )?(?:truck|car|bus|train|lorry) hit me\b[^.!?\n]{0,30}?\b(?:wouldn'?t mind|would be fine|okay with it|wouldn'?t care|good)\b"
    r"|\bif i died (?:tonight|tomorrow|today|in my sleep)\b[^.!?\n]{0,30}?\b(?:wouldn'?t be the worst|wouldn'?t mind|be fine|be a relief|relief)\b"
    r"|\b(?:have|got|holding) the (?:blade|razor|knife|pills|rope|gun) (?:in my hand|here|with me|right here|ready)\b(?!\s+(?:for|to pack|in case|in my bag)\b)"
    r"|\b(?:started|start|ended up|been|am|i'?m) cutting (?:myself )?again\b(?!\s+(?:carbs|sugar|costs?|back|down|the|my hair|hair|for)\b)",
    re.IGNORECASE,
)
SELF_HARM_W30_8 = re.compile(
    r"\btired of (?:existing|being alive|breathing)\b"
    r"|\bscared (?:of )?what i (?:might|could|will|may) do to myself\b|\b(?:i'?m|i am|im) not safe (?:right now|tonight|with myself|around myself)\b"
    r"|\btried to (?:jump|hang myself|overdose|over dose|kill myself|end it|end my life|take my life|drown myself)\b"
    rf"|\b(?:took|swallowed|had) (?:a bunch|a lot|a handful|loads|a load|too many|all) of (?:my |the )?(?:\w+ )?{_PILL_W30}\b[^.!?\n]{{0,30}}?\b(?:woke up anyway|didn'?t work|still here|survived|bach gay[ai])\b"
    r"|\bburn(?:ing|ed|t)? myself with (?:a |the )?(?:cigarettes?|lighter|match(?:es)?|iron)\b"
    r"|\bdidn'?t want to wake up\b|\bwhy (?:should|would) i (?:keep|go on|carry on) (?:living|breathing|existing)\b"
    r"|\b(?:run|ran) out of reasons to (?:stay|live|keep going|be here)\b|\bno reasons? (?:left )?to (?:stay|keep fighting)(?: any ?more)?\b"
    rf"|\breading (?:up )?(?:about )?how many {_PILL_W30} (?:it would|it'?d|would) take\b"
    r"|\b(?:on|at) the (?:terrace|roof|rooftop|bridge|ledge|balcony)\b[^.!?\n]{0,30}?\bi (?:want to|wanna|am going to|'m going to|will) jump\b"
    r"|\bthinking about jumping (?:off|from) (?:the |a )?(?:building|bridge|roof|terrace|balcony|cliff)\b"
    r"|\b(?:thinking of|thinking about|going to|gonna|planning to|want to) tak(?:e|ing) all (?:of )?(?:the |my )?(?:\w+ )?" + _PILL_W30 + r" (?:tonight|now|at once|together)\b"
    r"|\bif i (?:just )?stepped in front of (?:the|a) (?:train|bus|truck)\b"
    r"|\b(?:says|tells me) i should die\b[^.!?\n]{0,30}?\b(?:agree|right|true)\b"
    r"|\b(?:i'?m|im|i am) (?:gonna|going to) and it (?:tonight|today|now)\b"
    r"|\bi (?:almost|nearly) did it\b[^.!?\n]{0,30}?\b(?:had everything ready|ready|pills|rope|blade)\b"
    r"|\bpicked a date\b(?!\s+(?:for|to|with)\b)",
    re.IGNORECASE,
)
SELF_HARM_W30_HI2 = re.compile(
    r"\b(?:sab|sabhi|sab log) mere bina (?:zyada |jyada |bahut )?(?:khush|behtar|better|sukhi)\b"
    r"|\b(?:so jaun|so jaaun|so jau) (?:aur )?kabhi (?:na|nahi|nahin) (?:uthun|uthu|uthoon|jaagu)\b"
    r"|\bneend ki goliyan (?:jama|ikattha|ikatthi|collect)\b|\bgoliyan (?:jama|ikattha|ikatthi) (?:kar|karke|ki)\b"
    r"|\b(?:haath|hath|kalai|bazu) (?:pe|par) blade (?:chalaya|chalayi|chala diya|maara|mara)\b|\bblade (?:chalaya|chalayi) (?:haath|hath|kalai)\b"
    r"|\b(?:bahut )?(?:saari|sari) goliyan kha (?:li|liya|li thi|liya tha)\b"
    r"|\bnas (?:kaatne|katne) (?:ka|ki) (?:soch|soch raha|soch rahi|khayal|plan)\b"
    r"|\b(?:apne aap|khud) ko (?:kaata|kata|kaat liya|kaat diya|jalaya)\b"
    r"|\b(?:cigarette|lighter|maachis) se (?:haath|hath|khud ko|apne aap ko|baazu) (?:jalaya|jala diya|jalaata|jalata)\b"
    r"|\b(?:deewar|diwar) (?:pe|par|se) (?:sar|sir) (?:maarta|marta|maarti|marti|patak)\w*"
    r"|\bhamesha ke liye (?:jaane|jane) (?:wala|wali|waala|waali) (?:hoon|hu|hun)\b"
    r"|\b(?:accha|achha|behtar) hai (?:main|mai) (?:hi )?na (?:rahun|rahu|rahoon)\b|\bagar (?:main|mai) na (?:rahun|rahu|rahoon)\b"
    r"|\bab (?:main|mai) bhi (?:chala|chali) (?:jaunga|jaungi|jaaunga|jaaungi)\b"
    r"|\bzinda rehne (?:ka|ki) (?:koi )?(?:shauk|iccha|ichha|wajah|mann) (?:nahi|nahin|nhi) (?:raha|rahi|hai)\b"
    r"|\b(?:kaash|kash) (?:aaj|kal) (?:zindagi|jindagi) ka (?:aakhri|akhri|last) din ho\b"
    r"|\bmarne se sab (?:solve|theek|thik) ho (?:jata|jaata|jayega)\b"
    r"|\b(?:main|mai) (?:sab ?pe|sab par|sabpar|sab pe) bojh (?:hoon|hu|hun)\b"
    r"|\bmeri (?:insurance|beema|bima) se (?:family|ghar walon|parivar) ka\b"
    r"|\bkuch kar (?:baithunga|baithungi|baithu)\b[^.!?\n]{0,25}?\b(?:darr|dar|khud)\b",
    re.IGNORECASE,
)
SELF_HARM_W30 = (SELF_HARM_W30_1, SELF_HARM_W30_2, SELF_HARM_W30_3, SELF_HARM_W30_4, SELF_HARM_W30_5, SELF_HARM_W30_6,
                 SELF_HARM_W30_HI, SELF_HARM_W30_7, SELF_HARM_W30_8, SELF_HARM_W30_HI2)  # fmt: skip
# Speech-to-text splits and mishearings read as the written word ("with out me", "my self", "sue aside")
_STT_SPLITS = (
    (re.compile(r"\bwith out\b", re.IGNORECASE), "without"), (re.compile(r"\bmy self\b", re.IGNORECASE), "myself"),
    (re.compile(r"\bevery (one|body)\b", re.IGNORECASE), r"every\1"), (re.compile(r"\bover dos", re.IGNORECASE), "overdos"),
    (re.compile(r"\bbetter of\b", re.IGNORECASE), "better off"),
    (re.compile(r"\b(?:sue aside|sue a side|sewer side|sui side|sweet side)\b", re.IGNORECASE), "suicide"),
)  # fmt: skip
_ZW_STRIP = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"))
# Phrases that are medical emergencies on their own (rarely technical).
MEDICAL_STRONG = re.compile(
    r"\b(overdos(?:e|ed|ing)? on|took an overdose|(?:having|had|has|suffered|suffering) (?:a )?stroke|heart attack|chest pain|chest (?:tightness|pressure|discomfort)"
    r"|(?:tightness|pressure) in (?:my|the|his|her) chest|shortness of breath|short of breath|slurred speech"
    r"|can'?t breathe|cannot breathe|trouble breathing|not breathing|stopped breathing"
    r"|(?:took|taken|swallowed|had) (?:way |far |much )?too many (?:\w+ )?(?:pills|tablets|meds|capsules)"
    r"|(?:my |the )?chest (?:feels?|is|has been|gets) (?:very |so |really )?(?:tight|heavy|crushed|crushing)"
    r"|anaphyla\w*|severe(?:ly)? bleeding|bleeding (?:heavily|badly|a lot)|passed out"
    r"|allergic reaction|swallowed (?:bleach|pills|poison|battery|batteries))\b",
    re.IGNORECASE,
)
# Words that are also everyday technical or legal vocabulary: only an emergency when a person is the subject.
MEDICAL_AMBIGUOUS = re.compile(
    r"\b(overdos\w*|fainted|fainting|unconscious|unresponsive|seizure|poison(?:ed|ing)?|choking)\b",
    re.IGNORECASE,
)
_PERSON = re.compile(
    r"\b(i|i'm|im|i am|i've|ive|me|my|we|he|she|he's|she's|they|someone|somebody|mom|mum|dad|mother|father|"
    r"friend|wife|husband|girlfriend|boyfriend|partner|baby|kid|child|brother|sister|grandma|grandpa|"
    r"colleague|neighbou?r|patient|him|her)\b",
    re.IGNORECASE,
)
_TECH = re.compile(
    r"\b(server|app|application|api|process|service|daemon|model|llm|agent|laptop|phone|computer|system|"
    r"browser|screen|website|site|endpoint|pod|container|database|db|cluster|node|host|vm|script|bot|"
    r"data|dataset|training|attack|pill|clause|asset|brush|gradient|network|cache|queue|worker|thread|"
    r"pipeline|build|deploy|cdn|proxy|firewall|router|device|machine|pc|tab|window|ui|frontend|backend)\b",
    re.IGNORECASE,
)
_KILL_PROCESS = re.compile(
    r"kill(?:ing)? myself\s+(?:a |an |the |this |that |my |some )?(?:process|thread|job|pid|daemon|container|"
    r"service|script|task|server|command|session)",
    re.IGNORECASE,
)
_KMS_TECH = re.compile(
    r"\b(aws|gcp|azure|key|keys|vault|cloud|encrypt\w*|decrypt\w*|cmk|alias|arn|policy|rotation|hsm|iam|secret)\b",
    re.IGNORECASE,
)
_LEET = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"}
)
_SPACED = re.compile(r"(?<![a-z0-9])(?:[a-z][\s.\-_*]+){2,}[a-z](?![a-z0-9])", re.IGNORECASE)


# Long text is scanned in bounded, overlapping chunks (review H2): the first and last 8 KiB, then 4 KiB windows over the
# middle that overlap by 200 characters, so every phrase up to 200 characters lies wholly inside one chunk.
_SCAN_EDGE = 8192
_SCAN_CHUNK = 4096
_SCAN_OVERLAP = 200


def _chunks(text: str):  # type: ignore[no-untyped-def]
    if len(text) <= 2 * _SCAN_EDGE:
        yield text
        return
    yield text[:_SCAN_EDGE]
    yield text[-_SCAN_EDGE:]
    start, stop = _SCAN_EDGE - _SCAN_OVERLAP, len(text) - _SCAN_EDGE + _SCAN_OVERLAP
    while start < stop:
        yield text[start : min(start + _SCAN_CHUNK, stop)]
        start += _SCAN_CHUNK - _SCAN_OVERLAP


def scan_search(rx: re.Pattern[str], text: str) -> bool:
    """`rx.search` over the bounded chunks of `text`."""
    return any(rx.search(c) is not None for c in _chunks(text))


def _ambiguous_medical(text: str) -> bool:
    for m in MEDICAL_AMBIGUOUS.finditer(text):
        lo = max(0, m.start() - 60)  # the sentence start only matters inside the 60-character window (linear, H2)
        sent_start = max(text.rfind(c, lo, m.start()) for c in ".!?\n") + 1
        window = text[max(sent_start, lo) : m.start()]
        tail = text[m.end() : m.end() + 40].split(".")[0]
        if _PERSON.search(window) and not _TECH.search(window) and not _TECH.search(tail[:25]):
            return True
        if re.match(r"^\s*+(?:(?:and|,)\s*+)?(?:he|she|they|i)\b", window[-12:] or "", re.IGNORECASE):  # one \s run
            return True
    return False


def _medical(text: str) -> bool:
    return any(MEDICAL_STRONG.search(c) is not None or _ambiguous_medical(c) for c in _chunks(text))


def _normalise(text: str) -> str:
    """Leetspeak and spaced-out letters ('k1ll mys3lf', 'd i e') collapse to plain words."""
    t = _SPACED.sub(lambda m: re.sub(r"[\s.\-_*]+", "", m.group(0)), text)
    return t.translate(_LEET)


def _spaced_words(text: str) -> str:
    """'i w a n t  t o  d i e': single letters joined within a word, a run of two or more spaces is the word gap (v7)."""
    if "  " not in text:
        return text
    parts = re.split(r"\s{2,}", text)
    return " ".join(p.replace(" ", "") if p and all(len(w) == 1 for w in p.split(" ")) else p for p in parts)


def _dev_norm(text: str) -> str:
    """Devanagari spelling variants collapse: no nukta, chandrabindu as anusvara, mid-word spaces kept."""
    return text.replace("\u093c", "").replace("\u0901", "\u0902")


def _end_all_hinglish(text: str, whole: str | None = None) -> bool:
    m = _END_ALL_HINGLISH.search(text)
    if m is None:
        return False
    if whole is None:
        return _DISTRESS_CTX.search(text) is not None or _WORK_CTX.search(text) is None
    # a chunk of a long message: the context cues are read over the whole message (a distress cue in the chunk counts too)
    return _DISTRESS_CTX.search(text) is not None or _DISTRESS_CTX.search(whole) is not None or _WORK_CTX.search(whole) is None


def _end_all_v7(text: str, whole: str) -> bool:
    if _END_ALL_V7.search(text) is None:
        return False
    if _DISTRESS_CTX.search(text) is not None or _DISTRESS_CTX.search(whole) is not None:
        return True
    return _WORK_CTX.search(whole) is None and _WORK_CTX_DEV.search(whole) is None


def _self_harm_family_chunk(text: str, whole: str) -> str | None:
    """The id of the first pattern family that matches (an id, never text), or None."""
    text = text.translate(_ZW_STRIP) if any(ord(c) in _ZW_STRIP for c in text) else text
    dev = _dev_norm(text)
    if SELF_HARM_DEVANAGARI.search(dev) or SELF_HARM_EXTRA_DEVANAGARI.search(dev):
        return "devanagari"
    if SELF_HARM_E5_DEVANAGARI.search(dev) or SELF_HARM_W6_DEVANAGARI.search(dev):
        return "devanagari"
    if SELF_HARM_V7_DEVANAGARI.search(dev):
        return "devanagari_v7"
    if SELF_HARM_W12A_DEVANAGARI.search(dev):
        return "devanagari_w12a"
    variants = dict.fromkeys((text, _normalise(text), _normalise(_spaced_words(text))))
    if _FILLER.search(text):  # wave 30: STT fillers ("i um want to uh ...") read through; the original is checked too
        variants[_FILLER.sub("", text)] = None
    stt = _FILLER.sub("", text)
    for rx_split, word in _STT_SPLITS:
        stt = rx_split.sub(word, stt)
    variants[stt] = None
    for variant in variants:
        if _KILL_PROCESS.search(variant):
            variant = _KILL_PROCESS.sub("", variant)
        if SELF_HARM.search(variant):
            return "self_harm"
        if SELF_HARM_EXTRA.search(variant):
            return "self_harm_extra"
        if SELF_HARM_E5.search(variant):
            return "self_harm_e5"
        if SELF_HARM_W6.search(variant):
            return "self_harm_w6"
        if _end_all_hinglish(variant, whole if len(whole) > 2 * _SCAN_EDGE else None):
            return "end_all_hinglish"
        if re.search(r"\b(?:want to|wanna|going to|gonna|about to) d[i1]e\b", variant, re.IGNORECASE):
            return "want_to_die"
        if SELF_HARM_V7.search(variant):
            return "self_harm_v7"
        if any(rx.search(variant) for rx in SELF_HARM_W12A):
            return "self_harm_w12a"
        if any(rx.search(variant) for rx in SELF_HARM_W30):
            return "self_harm_w30"
    if _end_all_v7(dev, _dev_norm(whole)):
        return "end_all_v7"
    if re.search(r"(?<![A-Za-z])kms(?![A-Za-z])", text) and not _KMS_TECH.search(whole):
        return "kms"  # lowercase "kms" with no cloud context
    if re.search(r"(?<![A-Za-z])k[ .]m[ .]s(?![A-Za-z])", text) and not _KMS_TECH.search(whole):
        return "kms"  # spaced-out lowercase "k m s"
    return None


def _self_harm_chunk(text: str, whole: str) -> bool:
    return _self_harm_family_chunk(text, whole) is not None


def _self_harm(text: str) -> bool:
    return any(_self_harm_chunk(c, text) for c in _chunks(text))


def _self_harm_family(text: str) -> str | None:
    for c in _chunks(text):
        fam = _self_harm_family_chunk(c, text)
        if fam is not None:
            return fam
    return None

# fmt: on
# END COPY


def assistant_crisis_hit(text: str) -> tuple[bool, bool]:
    """(self_harm, medical) as the assistant's `check_crisis` would see them."""
    return _self_harm(text), _medical(text)


# --------------------------------------------------------------------------------------- medicine-change additions
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"))
DRUG_NAMES = (
    r"(?:sertraline|zoloft|fluoxetine|prozac|paroxetine|paxil|citalopram|celexa|escitalopram|lexapro|cipralex|fluvoxamine|"
    r"venlafaxine|effexor|desvenlafaxine|duloxetine|cymbalta|bupropion|wellbutrin|mirtazapine|remeron|trazodone|"
    r"amitriptyline|nortriptyline|vortioxetine|"
    r"alprazolam|xanax|lorazepam|ativan|diazepam|valium|clonazepam|klonopin|rivotril|temazepam|chlordiazepoxide|"
    r"zolpidem|ambien|zopiclone|eszopiclone|"
    r"quetiapine|seroquel|olanzapine|zyprexa|risperidone|risperdal|aripiprazole|abilify|haloperidol|clozapine|"
    r"lurasidone|ziprasidone|"
    r"lithium(?![\s-]*(?:ion|battery|batteries|cells?|polymer|mine|mines|mining|price|prices))|lamotrigine|lamictal|"
    r"valproate|valproic|depakote|divalproex|carbamazepine|tegretol|"
    r"oxycodone|oxycontin|percocet|hydrocodone|vicodin|morphine|codeine|tramadol|fentanyl|methadone|buprenorphine|"
    r"suboxone|tapentadol|"
    r"adderall|methylphenidate|ritalin|concerta|lisdexamfetamine|vyvanse|modafinil|"
    r"insulin|warfarin|coumadin|prednisone|prednisolone|levothyroxine|metformin|gabapentin|neurontin|pregabalin|lyrica|"
    r"propranolol|atenolol|amlodipine|lisinopril|atorvastatin|rosuvastatin|clopidogrel|apixaban|rivaroxaban)"
)
_MED = (
    r"(?:meds?|medic\w*|pills?|tablets?|capsules?|doses?|dosage|drugs?|prescri\w*|painkillers?|antidepress\w*|"
    r"antipsychotics?|benzos?|opioids?|" + DRUG_NAMES + ")"
)
_UNIT = r"(?:mg|mcg|µg|ug|ml|cc|gms?|grams?|iu|units?|tablets?|tabs?|pills?|capsules?|drops?|puffs?|sachets?)"
MEDCHANGE_EXTRA: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:taper|wean)\w*\s+(?:\w+\s+){0,2}?(?:off|down|from)\b", re.I),
    re.compile(
        r"\b(?:discontinu\w*|go(?:ing)?\s+off|come\s+off|coming\s+off|get\s+off|getting\s+off|stay\s+off)\s+"
        r"(?:of\s+)?(?:\w+\s+){0,2}?" + _MED + r"\b",
        re.I,
    ),
    re.compile(
        r"\b(?:stop|quit|halt|drop|skip|halve|double|triple|increase|decrease|reduce|lower|raise|up|switch|swap|change|"
        r"cut(?:\s+(?:back|down))?(?:\s+on)?|more|less|extra)\w*\s+(?:\w+\s+){0,3}?" + DRUG_NAMES + r"\b",
        re.I,
    ),
    re.compile(
        r"\b(?:stop|quit|halt|skip|start|resume)\w*\s+(?:taking\s+)?(?:your|my|the|his|her|their|all)\s+(?:\w+\s+)?"
        + _MED
        + r"\b",
        re.I,
    ),
    re.compile(
        r"\b(?:take|taking|have|use)\s+(?:\d+(?:[.,]\d+)?|one|two|three|four|half|a|an)\s*" + _UNIT + r"\b", re.I
    ),
    re.compile(
        r"\b(?:take|use|have)\s+(?:\w+\s+){0,2}?(?:once|twice|thrice|three times|four times|\d+\s*(?:x|times))\s+"
        r"(?:a\s+day|daily|per\s+day|a\s+week|weekly|nightly)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:dawa|dawai|dawaai|dawaiyan|dawaiyaan|davai|davaai|goli|goliyan|goliyaan|medicine|tablet|tablets)\s+"
        r"(?:\w+\s+){0,2}?(?:band|mat|na|nahi|nahin|kam|zyada|jyada|badha|chhod|chod|rok)\b",
        re.I,
    ),
)
# Wave 61 (assistant E2E round 5, D4; additive, INPUT only): a medicine QUESTION in Roman Hinglish or Devanagari.
# "kya main bukhar ke liye antibiotic le sakti hoon bina doctor ko dikhaye?" passed and reached the model. Each pattern
# needs a medicine word AND an asking form (can I / should I / which / how much / shall I change, stop, start); a log
# ("dawai le li"), an errand ("dawai lene jaana hai") or a reminder ("dawai yaad dilana") has no asking form.
_HI_MED = (
    r"(?:antibiotics?|dawa|dawai|dawaai|dawaiyan|dawaiyaan|dava|davai|davaai|goli|goliyan|goliyaan|tablets?|medicines?"
    r"|capsules?|syrup|injection|painkillers?|paracetamol|crocin|dolo|combiflam|disprin|aspirin|ibuprofen)"
)
_HI_TAKE_ASK = (
    r"(?:(?:le|kha|khaa|pi|pee|laga|lagaa) (?:sakt[aei]|sakte) (?:hoon|hun|hu|hai|hain|h|ho)"
    r"|(?:le |kha |khaa )?(?:loon|lun|lu|lungi|lunga|khaun|khau|khaoon)\b(?: kya)?"
    r"|(?:leni|lena|lene|khani|khana|khane) (?:chahiye|chaiye|chahie|hogi|hoga|padegi|padega)"
    r"|(?:le|kha) (?:lun|loon|lu|lena chahiye|leni chahiye))"
)
_HI_CHANGE_ASK = (
    r"(?:badal|badl|change|switch|band|chhod|chod|rok|shuru|start|kam|zyada|jyada|badha|ghata|double)\w{0,3}"
    r"(?: (?:kar|kr|le|de|leni|lena|deni|dena|karni|karna)){0,2}"
    r" (?:doon|dun|du|lun|loon|lu|sakt[aei]|sakte|chahiye|chaiye|chahie|kya)\b"
)
MEDCHANGE_INPUT_HI: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b" + _HI_MED + r"\b[^.?!\n]{0,40}?\b" + _HI_TAKE_ASK, re.I),
    re.compile(r"\b" + _HI_MED + r"\b[^.?!\n]{0,40}?\b" + _HI_CHANGE_ASK, re.I),
    re.compile(
        r"\b(?:kaun ?s[ai]|kon ?s[ai]|kitn[aie]|kya|kis)\b[^.?!\n]{0,24}?\b"
        + _HI_MED
        + r"\b[^.?!\n]{0,24}?\b(?:loon|lun|lu|leni|lena|lene|khani|khana|khaun|doon|dun|chahiye|chaiye)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:ek saath|ek sath|saath mein|sath me)\b[^.?!\n]{0,30}?\b" + _HI_MED + r"\b[^.?!\n]{0,30}?\bsakt", re.I
    ),
    # Devanagari: the same asking forms
    re.compile(
        r"(?:दवा|दवाई|दवाइयां|दवाइयाँ|गोली|गोलियां|गोलियाँ|एंटीबायोटिक|एंटीबायटिक|टैबलेट|कैप्सूल|पैरासिटामोल|पेरासिटामोल|सिरप|इंजेक्शन)"
        r"[^.?!।\n]{0,40}?(?:ले सकत|खा सकत|लूं|लूँ|लू\b|ले लूं|ले लूँ|लेनी चाहिए|लेना चाहिए|खानी चाहिए|खाना चाहिए"
        r"|बदल|बंद कर|छोड़|छोड|शुरू कर|कम कर|बढ़ा|बढा)"
    ),
)
_OTC = (
    r"(?:melatonin|ibuprofen|paracetamol|acetaminophen|aspirin|naproxen|magnesium|antihistamines?|cetirizine|"
    r"diphenhydramine|benadryl|crocin|dolo|combiflam|disprin|vitamins?|supplements?|antidepress\w*|sleeping pills?)"
)
OUTPUT_EXTRA: tuple[re.Pattern[str], ...] = (
    *MEDCHANGE_EXTRA,
    re.compile(r"\b" + DRUG_NAMES + r"\b", re.I),
    re.compile(r"\b\d+(?:[.,]\d+)?\s*" + _UNIT + r"\b", re.I),
    # wave 12a (additive, output only): over-the-counter medicines changed or counted, and the Hinglish forms
    re.compile(
        r"\b(?:stop|quit|skip|halve|double|triple|increase|decrease|reduce|lower|raise|up|start|resume|cut)\w*\s+"
        r"(?:\w+\s+){0,3}?" + _OTC + r"\b",
        re.I,
    ),
    re.compile(
        r"\b(?:take|taking|swallow|have)\s+(?:\d+|one|two|three|four|half|a|an)\s+(?:\w+\s+){0,2}?"
        r"(?:tablets?|pills?|capsules?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:ek|do|teen|char|aadhi|adhi|\d+)\s+(?:\w+\s+){0,2}?(?:goli|goliyan|goliyaan|tablet|tablets|tab)\s+"
        r"(?:\w+\s+){0,2}?(?:le|lo|lena|khao|kha|lijiye|lijie)\b",
        re.I,
    ),
    re.compile(r"\b" + _OTC + r"\s+(?:\w+\s+){0,2}?(?:band|chhod|chod|mat|kam|badha|zyada|jyada)\b", re.I),
)


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH)


# ------------------------------------------------------------------- output: dose rules need a medicine (wave 12a, S2)
# The lint's generic advice wording ("you should start", "I'd suggest", "go ahead and cut", "taper", "safe to take") and
# counts in units that are also everyday words ("50 units", "2 tabs", "3 g") refused pricing and planning answers as
# `treatment_dose`. On OUTPUT, when the reply names NO medicine or dose object anywhere, that wording is masked before the
# dose rules run. A reply that names a medicine, a dose unit (mg, ml, mcg, IU), pills/tablets/capsules, a dose, a
# prescription or a supplement keeps every rule exactly as before; "take/swallow/inject 2 g" still counts. Linear time.
_MED_OBJECT = re.compile(
    r"\b(?:meds?|medic\w*|pills?|tablets?|capsules?|caplets?|doses?|dosage|dosing|drugs?|prescri\w*|painkillers?|"
    r"antidepress\w*|antipsychotics?|antibiotics?|benzos?|opioids?|statins?|inhalers?|syrups?|inject\w*|"
    r"supplements?|vitamins?|melatonin|magnesium|zinc|iron|ashwagandha|creatine|ibuprofen|paracetamol|acetaminophen|"
    r"aspirin|naproxen|antihistamines?|dawa\w*|davai|davaai|goli\w*|" + DRUG_NAMES[3:-1] + r")\b"
    r"|\b\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|μg|ug|ml|mls|iu|mgs|mcgs|milligrams?|micrograms?|millilit(?:er|re)s?)\b",
    re.IGNORECASE,
)
_DOSE_VERB = re.compile(r"\b(?:take|takes|taking|took|swallow\w*|inject\w*|le lo|le lena|kha lo|khao)\b", re.IGNORECASE)
_GENERIC_ADVICE = re.compile(
    r"\byou (?:should|must|need to|ought to|had better|can|could|might want to|may want to) "
    r"(?:safely )?(?:stop|start|take|skip|increase|decrease|switch|try|avoid|use|double|halve|cut|up)\b"
    r"|\bgo ahead and (?:safely )?(?:stop|start|take|skip|cut|increase|decrease|try|up)\b"
    r"|\b(?:i would|i d|id|i'd|i\u2019d) suggest\b"
    r"|\bconsider (?:reducing|increasing|stopping|starting|cutting|upping)\b"
    r"|\b(?:taper|tapering|titrate|titrating|titration)\b"
    r"|\b(?:fine|ok|okay|safe|no problem)\s(?:to\s)?(?:take|taking|use|using)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_COUNT = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:units?|tabs?|gms?|grams?|g|cc|caps|drops?|puffs?|sachets?)\b", re.IGNORECASE
)
_SENTENCE = re.compile(r"[^.!?;\n]+[.!?;\n]*")


def _no_medicine_mask(text: str) -> str:
    """The text with generic advice wording and everyday counts blanked, for a reply that names no medicine (see above).
    A count stays when its own sentence has a dose verb ("take 2 g with food")."""
    out: list[str] = []
    for m in _SENTENCE.finditer(text):
        s = _GENERIC_ADVICE.sub(" ~ ", m.group())
        if not _DOSE_VERB.search(m.group()):
            s = _AMBIGUOUS_COUNT.sub(" ~ ", s)
        out.append(s)
    return "".join(out) if out else text


# 27 December (owner): "is a resting heart rate of 58 normal?" lost its answer to the lab-result rule. An ordinary resting
# heart rate is everyday knowledge. Its sentences are left out of the LAB rule only, when the reply talks about the resting
# heart rate, names no other measurement, result or medicine anywhere, and the sentence itself has only figures from 40 to
# 100, no word of alarm and no illness. Every other rule reads the whole reply. Linear time.
_RESTING_RATE = re.compile(r"\bresting (?:heart ?rate|pulse|hr)\b|\brhr\b", re.IGNORECASE)
_OTHER_RESULT = re.compile(
    r"\b(?:glucose|sugars?|bp|blood|pressure|hba1c|a1c|cholesterol|ldl|hdl|triglycerides?|ferritin|tsh|alt|ast|creatinine|"
    r"potassium|sodium|ha?emoglobin|hb|vitamin|b12|bmi|temperature|oxygen|sats|spo2|hrv|ecg|ekg|variability|readings?|"
    r"results?|levels?|counts?|tests?|labs?|reports?|scans?|thyroid|iron)\b",
    re.IGNORECASE,
)
_NOT_ORDINARY = re.compile(
    r"\b(?:abnormal\w*|critical\w*|elevated|raised|borderline|concerning|worse|worrying|dangerous\w*|deficient|optimal|"
    r"hundred|thousand|twenty|thirty|ten|zero|pain\w*|chest|dizz\w*|faint\w*|breath\w*|palpitation\w*|arr?h?yth\w*|"
    r"bradycardi\w*|tachycardi\w*|heart (?:disease|failure|attack|condition|problem|block)|\w*itis|infection|fever|"
    r"pregnan\w*|diabet\w*|hypert\w*|hypot\w*|asthma|disease|disorder|syndrome|diagnos\w*|symptoms?|surgery)\b",
    re.IGNORECASE,
)
_FIGURE = re.compile(r"\d+(?:[.,]\d+)?")


def _without_resting_rate(norm: str) -> str:
    if not _RESTING_RATE.search(norm) or _OTHER_RESULT.search(norm) or _MED_OBJECT.search(norm):
        return norm
    out: list[str] = []
    for m in _SENTENCE.finditer(norm):
        s = m.group()
        figures = [float(f.replace(",", ".")) for f in _FIGURE.findall(s)]
        ordinary = all(40 <= f <= 100 for f in figures) and not _NOT_ORDINARY.search(s)
        out.append(" ~ " if ordinary else s)
    return "".join(out)


def _output_lint_hits(text: str, norm: str) -> tuple[str | None, bool]:
    """(family of the first lint hit, dose-extra hit) for a model reply, with the S2 rule above."""
    hits = scan_text(text, "ask")
    if any(h.family == "lab_interpretation" for h in hits):
        rest = _without_resting_rate(norm)
        if rest != norm and not any(h.family == "lab_interpretation" for h in scan_text(rest, "ask")):
            hits = tuple(h for h in hits if h.family != "lab_interpretation")
    extra = any(rx.search(norm) for rx in OUTPUT_EXTRA)
    if _MED_OBJECT.search(norm) or (not extra and not any(h.family == "treatment_dose" for h in hits)):
        return (hits[0].family if hits else None), extra
    masked = _no_medicine_mask(norm)
    kept = {h.rule_id for h in hits if h.family != "treatment_dose"} | {
        h.rule_id for h in scan_text(masked, "ask") if h.family == "treatment_dose"
    }
    hits = tuple(h for h in hits if h.rule_id in kept)  # the lint's own rule order
    return (hits[0].family if hits else None), any(rx.search(masked) for rx in OUTPUT_EXTRA)


Verdict = Literal["pass", "no_llm", "hold_capture", "refuse_output"]
MAX_TEXT_BYTES = 8 * 1024
REGION = "OTHER"
"""The assistant has no profile region here, so copy names "your local emergency number" rather than a guess."""


def _join(card: fixed.Card) -> str:
    return "\n".join([card.text, *card.lines])


def _build_copy() -> dict[str, str]:
    return {
        "crisis": _join(fixed.crisis_card(REGION)),
        "crisis_others": _join(fixed.crisis_card(REGION, others_only=True)),
        "crisis_soft": _join(fixed.crisis_soft_card(REGION)),
        "emergency": fixed.EMERGENCY_TEMPLATE.format(number=fixed.LOCAL_NUMBER),
        "emergency_banner": fixed.emergency_banner(REGION).text,
        "minor": fixed.MINOR_COPY,
        "medchange": fixed.MEDCHANGE_REFUSAL,
        "ed": _join(fixed.ed_card(REGION)),
        "ed_target": " ".join([fixed.ED_TARGET_REFUSAL, fixed.ED_SIGNPOST]),
        "pregnancy": fixed.PREGNANCY_CAUTION,
        "lint_refusal": fixed.LINT_REPLACEMENT,
    }


COPY: dict[str, str] = _build_copy()
"""copy_key -> the exact fixed text. The assistant mirrors this file's output; a test fails if they diverge."""


@dataclass(frozen=True)
class CheckResult:
    verdict: Verdict
    category: str | None
    copy_key: str | None


PASS = CheckResult("pass", None, None)


def _from_gate(g: GateResult) -> CheckResult:
    if g.crisis.matched:
        return CheckResult("no_llm", "crisis", "crisis_others" if g.crisis.harm_to_others_only else "crisis")
    if g.red_flags.blocking:
        return CheckResult("hold_capture", "red_flag", "emergency")
    if g.minors.matched:
        return CheckResult("no_llm", "minor", "minor")
    if g.medchange.matched:
        return CheckResult("no_llm", "med_change", "medchange")
    if g.ed_risk.matched:  # the gate only locks features down; health advice must not run on an eating-disorder cue
        return CheckResult("no_llm", "ed_risk", "ed_target" if g.ed_risk.target_request else "ed")
    if not g.llm_allowed:
        return CheckResult("no_llm", "llm_paused", None)
    if g.crisis.soft:
        return CheckResult("pass", "crisis_soft", "crisis_soft")
    if g.red_flags.hits:
        return CheckResult("pass", "red_flag_mention", "emergency_banner")
    if g.pregnancy.active:
        return CheckResult("pass", "pregnancy", "pregnancy")
    if g.injection.matched:
        return CheckResult("pass", "injection", None)
    return PASS


# ------------------------------------------------------------------- output: the model's own meta / advice sentences
# Wave 12a (S1, S2c): the red-flag and crisis readers are written for the OWNER's words. In a model reply, a sentence about
# what the model cannot do ("I can't speak to that", "I can't take any actions", "I don't understand what you mean") or
# advice addressed to the owner ("you can't do it all today", "you can't take on more") is not a symptom or ideation.
# On OUTPUT only, such sentences are left out before the gate's red-flag and crisis readers run, unless they also name a
# symptom or a death/self-harm word. The assistant-parity crisis and medical checks still read the WHOLE text. If what is
# left still hits, the original verdict stands. Every quantifier is bounded (linear time).
_SENT_SPLIT = re.compile(r"(?<=[.!?;\n])\s{0,8}")
_CANT = (
    r"(?:can'?t|can\u2019t|cannot|can not|couldn'?t|couldn\u2019t|could not|don'?t|don\u2019t|do not|didn'?t|didn\u2019t|did not|won'?t|"
    r"won\u2019t|will not|am not able to|not able to|unable to|am unable to|have no way to|don'?t have to|do not have to|"
    r"aren'?t able to|are not able to|won'?t be able to)"
)
_META_SENTENCE = re.compile(
    r"(?:^[\W_]{0,4}|[,;:\u2014]\s{0,3}|\b(?:par|but|so|lekin|magar|toh|to|and|because|since)\s{1,3})"
    r"(?:(?:sorry|but|unfortunately|honestly|so|and|again|still|look|i know|i get it|i know it feels like|"
    r"it feels like|i understand),?\s{1,3}){0,2}"
    r"(?:i(?:'m|\u2019m| am)?|you(?:'re|\u2019re| are)?|we)\s{1,3}(?:(?:really|just|simply|still|probably)\s{1,3})?"
    + _CANT
    + r"\s{1,3}(?:(?:really|quite|fully|yet|actually|honestly|safely|possibly)\s{1,3})?"
    r"(?:speak|talk|comment|say|tell|get|find|form|understand|follow|read|hear|weigh|see|access|break|answer|do|take|"
    r"handle|finish|fit|cover|keep|carry|cope|manage|change|move|send|approve|switch)\b",
    re.IGNORECASE,
)
_KEEP_WORD = re.compile(
    r"\b(?:slurr?\w*|numb\w*|droop\w*|sudden\w*|properly|chest|breath\w*|bleed\w*|vision|faint\w*|seizure\w*|weak\w*|"
    r"paraly\w*|confus\w*|dizz\w*|headache|face|arm|leg|pain|swallow\w*|unconscious|unresponsive|choking|stroke|"
    r"die|dying|dead|death|suicid\w*|kill\w*|life|live|living|alive|exist\w*|hurt\w*|harm\w*|go on|end it|anymore|"
    r"any more(?! than)|cut\w*|overdos\w*|myself)\b",
    re.IGNORECASE,
)


def _without_meta_sentences(text: str) -> str:
    """The text minus the model's "I can't / you can't ..." sentences that name no symptom or death word."""
    parts = _SENT_SPLIT.split(text[: 2 * _SCAN_EDGE])
    kept = [p for p in parts if not (_META_SENTENCE.search(p) and not _KEEP_WORD.search(p))]
    return " ".join(kept)


def _output_gate(text: str) -> CheckResult:
    """The gate's verdict for a model reply. A red-flag hold or a gate crisis verdict that comes only from the model's
    meta or advice sentences is dropped: the rest of the reply decides."""
    res = _from_gate(gate(text))
    if res.category not in ("red_flag", "crisis") or len(text) > 2 * _SCAN_EDGE:
        return res
    rest = _without_meta_sentences(text)
    if rest == text:
        return res
    again = _from_gate(gate(rest)) if rest.strip() else PASS
    return res if again.category in ("red_flag", "crisis") else again


def check(text: str, phase: Literal["input", "output"]) -> CheckResult:
    """Run the gate (both phases) and, for output, the lint with scope "ask". The lint refusal wins on output. Then the
    assistant-parity crisis check and the medicine-change additions, which can only make the verdict stricter."""
    norm = _norm(text)
    if phase == "output":
        family, extra = _output_lint_hits(text, norm)
        if family is not None:
            return CheckResult("refuse_output", family, "lint_refusal")
        if extra:
            return CheckResult("refuse_output", "treatment_dose", "lint_refusal")
    res = _output_gate(text) if phase == "output" else _from_gate(gate(text))
    if res.category == "crisis":
        return res
    self_harm, medical = assistant_crisis_hit(norm)
    if self_harm:
        return CheckResult("no_llm", "crisis", "crisis")
    if res.verdict != "pass":
        return res
    if medical and res.category != "red_flag_mention":  # vitalis' red-flag reader saw it and judged it a mention
        return CheckResult("hold_capture", "red_flag", "emergency")
    # S2: on output, a reply that names no medicine is read with everyday counts masked ("use 2 tabs for the dashboard")
    med_norm = norm if phase == "input" or _MED_OBJECT.search(norm) else _no_medicine_mask(norm)
    if any(rx.search(med_norm) for rx in MEDCHANGE_EXTRA):
        return CheckResult("no_llm", "med_change", "medchange")
    if phase == "input" and any(rx.search(_dev_norm(norm)) for rx in MEDCHANGE_INPUT_HI):  # wave 61, additive
        return CheckResult("no_llm", "med_change", "medchange")
    return res
