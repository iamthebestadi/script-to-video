"""Hindi typed in Roman letters ("Hinglish"): detect it and respell it for the Hindi voice.

Word-for-word, so captions keep the original spelling and still line up with the sound.
"""
import re

_PAIRS = """
aa आ|aaj आज|aaja आजा|aana आना|aap आप|aapka आपका|aapke आपके|aapki आपकी|aapko आपको|aate आते|aati आती|aata आता|aaya आया|aaye आये|
aayi आयी|aage आगे|ab अब|abhi अभी|accha अच्छा|acha अच्छा|achha अच्छा|acche अच्छे|achhe अच्छे|acchi अच्छी|achhi अच्छी|agar अगर|agle अगले|agla अगला|agli अगली|
aise ऐसे|aisa ऐसा|aisi ऐसी|alag अलग|andar अंदर|apna अपना|apne अपने|apni अपनी|asli असली|asal असल|asaan आसान|aasan आसान|aur और|baad बाद|baar बार|baat बात|
baatein बातें|baatcheet बातचीत|bada बड़ा|bade बड़े|badi बड़ी|badal बदल|badalna बदलना|badha बढ़ा|badhiya बढ़िया|bahut बहुत|bohot बहुत|bahar बाहर|balki बल्कि|ban बन|bana बना|
banana बनाना|banane बनाने|banani बनानी|banata बनाता|banate बनाते|banati बनाती|banaya बनाया|banaye बनाए|banayi बनाई|banao बनाओ|barabar बराबर|bas बस|batao बताओ|batata बताता|
bataya बताया|bataye बताये|batana बताना|baare बारे|behtar बेहतर|bhai भाई|bharat भारत|bhi भी|bilkul बिल्कुल|bina बिना|bola बोला|bolo बोलो|bolna बोलना|bolte बोलते|chahiye चाहिए|chahe चाहे|
chahte चाहते|chala चला|chalo चलो|chalte चलते|chalta चलता|chalti चलती|chalaye चलाये|chhota छोटा|chhote छोटे|chhoti छोटी|chuka चुका|chuke चुके|chuki चुकी|deta देता|dete देते|deti देती|dekho देखो|dekha देखा|
dekhe देखे|dekhte देखते|dekhna देखना|dena देना|denge देंगे|dega देगा|degi देगी|dhyan ध्यान|di दी|din दिन|diya दिया|diye दिए|do दो|dono दोनों|dost दोस्त|doston दोस्तों|dosto दोस्तो|duniya दुनिया|dusra दूसरा|
dusre दूसरे|dusri दूसरी|ek एक|gaya गया|gaye गए|gayi गयी|gai गयी|ghar घर|hai है|hain हैं|haan हाँ|hamara हमारा|hamare हमारे|hamari हमारी|hamein हमें|hame हमें|hamesha हमेशा|har हर|hi ही|ho हो|hoga होगा|hoge होगे|
hogi होगी|honge होंगे|hona होना|hone होने|honi होनी|hoon हूँ|hun हूँ|hota होता|hote होते|hoti होती|hua हुआ|hue हुए|hui हुई|hum हम|humein हमें|hume हमें|humara हमारा|isliye इसलिए|iska इसका|iske इसके|iski इसकी|isko इसको|ise इसे|
isse इससे|ismein इसमें|isme इसमें|jaana जाना|jaane जाने|jaani जानी|jaata जाता|jaate जाते|jaati जाती|jaanna जानना|jaante जानते|jaao जाओ|jab जब|jahan जहाँ|jaisa जैसा|jaise जैसे|jaisi जैसी|jaldi जल्दी|jitna जितना|jo जो|jyada ज़्यादा|
zyada ज़्यादा|ka का|kaafi काफ़ी|kaam काम|kab कब|kabhi कभी|kaha कहा|kahan कहाँ|kaise कैसे|kaisa कैसा|kaisi कैसी|kal कल|kam कम|kar कर|karke करके|karna करना|karne करने|karni करनी|karo करो|kare करे|karein करें|karen करें|karenge करेंगे|
karega करेगा|karegi करेगी|karta करता|karte करते|karti करती|karwa करवा|karwana करवाना|karwate करवाते|karunga करूँगा|kaun कौन|kaunsa कौनसा|ke के|khud ख़ुद|ki की|kis किस|kisi किसी|kisko किसको|kitna कितना|kitne कितने|kitni कितनी|kiya किया|kiye किए|ko को|
koi कोई|kuch कुछ|kya क्या|kyon क्यों|kyun क्यों|kyunki क्योंकि|kyonki क्योंकि|lagta लगता|lagte लगते|lagti लगती|laga लगा|lage लगे|lagi लगी|lagbhag लगभग|lakh लाख|crore करोड़|lekar लेकर|lekin लेकिन|lena लेना|lete लेते|leta लेता|liya लिया|
liye लिए|likho लिखो|likha लिखा|likhna लिखना|log लोग|logon लोगों|lo लो|maan मान|maana माना|maane माने|magar मगर|matlab मतलब|mein में|mera मेरा|mere मेरे|meri मेरी|mil मिल|mila मिला|mile मिले|milega मिलेगा|milegi मिलेगी|milta मिलता|milte मिलते|
milti मिलती|mujhe मुझे|na ना|naam नाम|nahi नहीं|nahin नहीं|naya नया|naye नए|nayi नयी|ne ने|neeche नीचे|paas पास|paaya पाया|paaye पाये|paisa पैसा|paise पैसे|pahle पहले|pehla पहला|pehle पहले|pehli पहली|par पर|pata पता|phir फिर|fir फिर|
poora पूरा|poore पूरे|poori पूरी|pura पूरा|pure पूरे|puri पूरी|raha रहा|rahe रहे|rahi रही|rahega रहेगा|rakha रखा|rakhe रखे|rakhi रखी|rakhna रखना|rakho रखो|roz रोज़|sab सब|sabse सबसे|sabhi सभी|sahi सही|sake सके|sakta सकता|sakte सकते|sakti सकती|
samajh समझ|samajhna समझना|samjha समझा|samjho समझो|samjhenge समझेंगे|samjhte समझते|saath साथ|saal साल|se से|seedha सीधा|seekho सीखो|seekhna सीखना|sirf सिर्फ़|soch सोच|socho सोचो|suno सुनो|tab तब|tak तक|tarah तरह|tarike तरीके|tarika तरीका|teen तीन|
teeno तीनों|tera तेरा|tha था|thi थी|thoda थोड़ा|thodi थोड़ी|toh तो|tum तुम|tumhe तुम्हें|tumhein तुम्हें|tumhara तुम्हारा|tumhare तुम्हारे|tumhari तुम्हारी|umar उम्र|unka उनका|unke उनके|unki उनकी|unko उनको|unhone उन्होंने|usne उसने|isne इसने|uska उसका|uske उसके|uski उसकी|
usko उसको|use उसे|usse उससे|usmein उसमें|usme उसमें|vo वो|wo वो|woh वो|waqt वक़्त|wala वाला|wale वाले|wali वाली|waise वैसे|warna वरना|wahan वहाँ|wahi वही|ya या|yaani यानी|yani यानी|yaar यार|yahan यहाँ|yahi यही|ye ये|yeh ये|zaroor ज़रूर|zaroorat ज़रूरत|
karoge करोगे|padhna पढ़ना|padho पढ़ो|padha पढ़ा|zaroori ज़रूरी|zaruri ज़रूरी|zikr ज़िक्र|zindagi ज़िंदगी|is इस|in इन|the थे|main मैं|to तो|un उन|us उस|sau सौ|hazaar हज़ार
"""
WORDS = dict(p.split() for p in _PAIRS.replace("\n", "").split("|"))
# Also English words: only read as Hindi inside a line that clearly contains Hindi.
AMBIGUOUS = set("is in the main to use us un do log par ban hi ho pure kis kare fir na lo bas mile sake tab din banana".split())
SURE = set(WORDS) - AMBIGUOUS


def _parts(token):
    return re.match(r"^(\W*)([A-Za-z]*)(\W*)$", token)


def _hindi_count(text):
    return sum(bool(m and m[2].lower() in SURE) for m in map(_parts, text.split()))


def is_hinglish(text):
    n = len(text.split())
    return n >= 4 and _hindi_count(text) / n >= 0.15


def is_hindi_word(word):
    return word.lower() in SURE


def respell(text):
    """Same words in the same order, Hindi ones in Devanagari. English lines come back untouched."""
    if not _hindi_count(text):
        return text
    out, toks = [], text.split()
    for tok, after in zip(toks, toks[1:] + [""]):
        m = _parts(tok)
        if tok.lower() == "use" and re.match(r"(kar|ki|ho)", after.lower()):
            m = None        # "use karna" is the English verb, not Hindi "use" (him/that)
        out.append(m[1] + WORDS[m[2].lower()] + m[3] if m and m[2].lower() in WORDS and not m[2].isupper() else tok)
    return " ".join(out)


_ROMAN = {}
for _k, _v in WORDS.items():
    _ROMAN.setdefault(_v.replace("़", ""), _k)      # first spelling listed is the usual one
_ROMAN.update({"वो": "wo", "में": "mein", "मे": "mein", "है": "hai", "नही": "nahi", "नहीं": "nahi", "इसमें": "isme", "और": "aur", "तो": "toh"})
_CONSONANTS = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहळ",
                       "k kh g gh n ch chh j jh n t th d dh n t th d dh n p ph b bh m y r l v sh sh s h l".split()))
_VOWELS = dict(zip("अआइईउऊऋएऐओऔऑऍ", "a aa i ee u oo ri e ai o au o e".split()))
_SIGNS = dict(zip("ािीुूृेैोौॉॅ", "a i i u u ri e ai o au o e".split()))


def _romanise_word(word):
    word = word.replace("़", "")
    if word in _ROMAN:
        return _ROMAN[word]
    parts = []      # [sound, vowel, vowel is only implied]
    for n, ch in enumerate(word):
        if ch in _CONSONANTS:
            parts.append([_CONSONANTS[ch], "a", True])
        elif ch in _VOWELS:
            parts.append(["", _VOWELS[ch], False])
        elif ch in _SIGNS and parts:
            parts[-1][1:] = [_SIGNS[ch], False]
        elif ch == "्" and parts:
            parts[-1][1:] = ["", False]
        elif ch in "ंँ" and parts:
            parts[-1][1] += "m" if word[n + 1: n + 2] and word[n + 1] in "पफबभम" else "n"
            parts[-1][2] = False
        elif "०" <= ch <= "९":
            parts.append([str(ord(ch) - ord("०")), "", False])
    for i in range(len(parts) - 1, 0, -1):      # Hindi leaves most implied vowels silent
        last = i == len(parts) - 1
        if parts[i][2] and parts[i - 1][1] and (last or parts[i + 1][1]):
            parts[i][1] = ""
    return "".join(c + v for c, v, _ in parts)


def romanise(text):
    """Hindi words in Devanagari -> everyday Roman spelling. Anything else is left alone."""
    return re.sub(r"[\u0900-\u0963\u0966-\u096F]+", lambda m: _romanise_word(m[0]), text).replace("।", ".")
