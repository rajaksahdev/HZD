# Review sheet: मराठी (mr)

Templates `alerts/templates/mr.toml` and `wards.toml`, SHA-256 `d84a6889b172f4c4`. Status: not reviewed.

Please check each line: is the meaning the same as the English, is it plain and calm, would someone in Mumbai say it this way, are the ward and area names right? Write your changes in the last column. Words in {braces} are filled in automatically; keep them. Spoken lines are read aloud by a computer voice, so numbers are written as words.

Please also listen to the voice: `python -m alerts.render --samples --audio` writes every message below as a WAV file in `data/alerts/samples/`. Note any word that is hard to make out, above all the alert level; it can be said differently from how it is written.

| Key | English | Current | Change to |
|---|---|---|---|
| `actions.ALL_CLEAR.text` | The earlier alert for this ward has ended. Keep watching for new updates. | या विभागासाठी आधी दिलेला इशारा संपला आहे. पुढील सूचनांकडे लक्ष ठेवा. | |
| `actions.FLOOD_AVOID_LOW_ROADS.text` | Avoid low-lying roads, subways and underpasses. Keep documents, medicines and a charged phone ready. | सखल रस्ते, सबवे आणि भुयारी मार्ग टाळा. महत्त्वाची कागदपत्रे, औषधे आणि चार्ज केलेला फोन तयार ठेवा. | |
| `actions.FLOOD_MOVE_UP.text` | If water starts to enter, move people, documents and medicines to a higher floor or the nearest shelter. Do not walk or drive through flood water. | घरात पाणी शिरू लागल्यास माणसे, कागदपत्रे आणि औषधे वरच्या मजल्यावर किंवा जवळच्या निवारा केंद्रात न्या. पुराच्या पाण्यातून चालू नका किंवा गाडी चालवू नका. | |
| `actions.HEAT_LIMIT_SUN.spoken` | Avoid outdoor work from noon to four in the afternoon. Drink water often. Check on elderly neighbours. | दुपारी बारा ते चार या वेळेत बाहेरचे काम टाळा. वारंवार पाणी प्या. वयस्कर शेजाऱ्यांची विचारपूस करा. | |
| `actions.HEAT_LIMIT_SUN.text` | Avoid outdoor work from 12:00 to 16:00. Drink water often. Check on elderly neighbours. | दुपारी 12 ते 4 या वेळेत बाहेरचे काम टाळा. वारंवार पाणी प्या. वयस्कर शेजाऱ्यांची विचारपूस करा. | |
| `actions.HEAT_STAY_COOL.spoken` | Stay indoors or in shade from eleven in the morning to five in the evening, and drink water often. Seek medical help for dizziness, confusion or hot, dry skin. | सकाळी अकरा ते संध्याकाळी पाच या वेळेत घरात किंवा सावलीत राहा आणि वारंवार पाणी प्या. चक्कर येणे, गोंधळल्यासारखे वाटणे किंवा त्वचा गरम व कोरडी पडल्यास त्वरित वैद्यकीय मदत घ्या. | |
| `actions.HEAT_STAY_COOL.text` | Stay indoors or in shade from 11:00 to 17:00 and drink water often. Seek medical help for dizziness, confusion or hot, dry skin. | सकाळी 11 ते संध्याकाळी 5 या वेळेत घरात किंवा सावलीत राहा आणि वारंवार पाणी प्या. चक्कर येणे, गोंधळल्यासारखे वाटणे किंवा त्वचा गरम व कोरडी पडल्यास त्वरित वैद्यकीय मदत घ्या. | |
| `events.flood` | Urban flooding | पाणी साचणे | |
| `events.heat` | Heat stress | तीव्र उष्णता | |
| `headline.alert_flood` | {level}: flooding likely in ward {place} | {level}: {place} येथे पाणी साचण्याची शक्यता | |
| `headline.alert_heat` | {level}: dangerous heat in ward {place} | {level}: {place} येथे धोकादायक उष्णता | |
| `headline.cancel_flood` | Flood alert for ward {place} has ended | {place} साठी पाणी साचण्याचा इशारा संपला | |
| `headline.cancel_heat` | Heat alert for ward {place} has ended | {place} साठी उष्णतेचा इशारा संपला | |
| `headline.update_flood` | Updated {level}: flooding likely in ward {place} | सुधारित {level}: {place} येथे पाणी साचण्याची शक्यता | |
| `headline.update_heat` | Updated {level}: dangerous heat in ward {place} | सुधारित {level}: {place} येथे धोकादायक उष्णता | |
| `levels.ended` | Alert ended | इशारा संपला | |
| `levels.orange` | Orange alert | ऑरेंज अलर्ट | |
| `levels.red` | Red alert | रेड अलर्ट | |
| `levels.yellow` | Yellow alert | यलो अलर्ट | |
| `pictograms.all_clear` | Alert ended | इशारा संपला | |
| `pictograms.avoid_noon` | Avoid the midday sun | दुपारचे ऊन टाळा | |
| `pictograms.doctor` | Dizzy? Get medical help | चक्कर आल्यास डॉक्टर | |
| `pictograms.move_up` | Move to a higher floor | वरच्या मजल्यावर जा | |
| `pictograms.no_underpass` | Avoid underpasses | भुयारी मार्ग टाळा | |
| `pictograms.no_wading` | Don't walk through water | पाण्यातून चालू नका | |
| `pictograms.ready_bag` | Keep documents ready | कागदपत्रे तयार ठेवा | |
| `pictograms.shade` | Stay in the shade | सावलीत राहा | |
| `pictograms.water` | Drink water often | वारंवार पाणी प्या | |
| `text.emergency` | Emergency 112 · BMC disaster helpline 1916 | आपत्कालीन 112 · BMC आपत्ती हेल्पलाइन 1916 | |
| `text.emergency_spoken` | In an emergency, call one one two. | आपत्कालीन परिस्थितीत एक एक दोन वर फोन करा. | |
| `text.low_trust` | The forecast models disagree, so this may change. | हवामान अंदाजांमध्ये तफावत आहे, त्यामुळे परिस्थिती बदलू शकते. | |
| `text.official` | HazardLens is a prototype. Follow official IMD and BMC instructions. | HazardLens हा प्रोटोटाइप आहे. IMD व BMC च्या अधिकृत सूचनांचे पालन करा. | |
| `text.official_spoken` | Follow official instructions from the weather department and the municipal corporation. | हवामान विभाग आणि महानगरपालिकेच्या अधिकृत सूचनांचे पालन करा. | |
| `text.test` | TEST message. Take no action. | चाचणी संदेश. कोणतीही कृती करू नका. | |
| `text.test_spoken` | This is a test message. Take no action. | हा चाचणी संदेश आहे. कोणतीही कृती करू नका. | |
| `text.unreviewed` | Translation not yet checked by a native speaker. | या भाषांतराची तपासणी अजून मातृभाषक व्यक्तीने केलेली नाही. | |
| `text.until` | Until {time}, {date} | {date}, {time} पर्यंत | |
| `text.until_spoken` | The alert holds {when}. | हा इशारा {when} लागू आहे. | |
| `time.date` | {weekday} {day} {month} | {weekday} {day} {month} | |
| `time.midnight` | midnight | मध्यरात्री | |
| `time.months` | January, February, March, April, May, June, July, August, September, October, November, December | जानेवारी, फेब्रुवारी, मार्च, एप्रिल, मे, जून, जुलै, ऑगस्ट, सप्टेंबर, ऑक्टोबर, नोव्हेंबर, डिसेंबर | |
| `time.on_weekday` | on {weekday} | {weekday} | |
| `time.parts.afternoon` | afternoon | दुपार | |
| `time.parts.evening` | evening | संध्याकाळ | |
| `time.parts.midnight` | midnight | मध्यरात्री | |
| `time.parts.morning` | morning | सकाळ | |
| `time.parts.night` | night | रात्री | |
| `time.spoken` | until {part} {day} | {day} {part}पर्यंत | |
| `time.today` | today | आज | |
| `time.tomorrow` | tomorrow | उद्या | |
| `time.weekdays` | Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday | सोमवार, मंगळवार, बुधवार, गुरुवार, शुक्रवार, शनिवार, रविवार | |
| `time.weekdays_spoken` |  | ['सोमवारी', 'मंगळवारी', 'बुधवारी', 'गुरुवारी', 'शुक्रवारी', 'शनिवारी', 'रविवारी'] | |

## Ward and area names

| Ward | English | Current | Change to |
|---|---|---|---|
| A | A (Colaba) | ए विभाग (कुलाबा) | |
| B | B (Dongri) | बी विभाग (डोंगरी) | |
| C | C (Bhuleshwar) | सी विभाग (भुलेश्वर) | |
| D | D (Grant Road) | डी विभाग (ग्रँट रोड) | |
| E | E (Byculla) | ई विभाग (भायखळा) | |
| F-N | F/North (Matunga) | एफ/उत्तर विभाग (माटुंगा) | |
| F-S | F/South (Parel) | एफ/दक्षिण विभाग (परळ) | |
| G-N | G/North (Dadar) | जी/उत्तर विभाग (दादर) | |
| G-S | G/South (Worli) | जी/दक्षिण विभाग (वरळी) | |
| H-E | H/East (Bandra East) | एच/पूर्व विभाग (वांद्रे पूर्व) | |
| H-W | H/West (Bandra West) | एच/पश्चिम विभाग (वांद्रे पश्चिम) | |
| K-E | K/East (Andheri East) | के/पूर्व विभाग (अंधेरी पूर्व) | |
| K-W | K/West (Andheri West) | के/पश्चिम विभाग (अंधेरी पश्चिम) | |
| L | L (Kurla) | एल विभाग (कुर्ला) | |
| M-E | M/East (Govandi) | एम/पूर्व विभाग (गोवंडी) | |
| M-W | M/West (Chembur) | एम/पश्चिम विभाग (चेंबूर) | |
| N | N (Ghatkopar) | एन विभाग (घाटकोपर) | |
| P-N | P/North (Malad) | पी/उत्तर विभाग (मालाड) | |
| P-S | P/South (Goregaon) | पी/दक्षिण विभाग (गोरेगाव) | |
| R-C | R/Central (Borivali) | आर/मध्य विभाग (बोरिवली) | |
| R-N | R/North (Dahisar) | आर/उत्तर विभाग (दहिसर) | |
| R-S | R/South (Kandivali) | आर/दक्षिण विभाग (कांदिवली) | |
| S | S (Bhandup) | एस विभाग (भांडुप) | |
| T | T (Mulund) | टी विभाग (मुलुंड) | |

## Whole messages

### alert · flood · orange · trust high

- **Headline:** ऑरेंज अलर्ट: के/पश्चिम विभाग (अंधेरी पश्चिम) येथे पाणी साचण्याची शक्यता  
  _Orange alert: flooding likely in ward K/West (Andheri West)_
- **Until:** मंगळवार 19 ऑगस्ट, मध्यरात्री पर्यंत  
  _Until midnight, Tuesday 19 August_
- **Instruction:** सखल रस्ते, सबवे आणि भुयारी मार्ग टाळा. महत्त्वाची कागदपत्रे, औषधे आणि चार्ज केलेला फोन तयार ठेवा.  
  _Avoid low-lying roads, subways and underpasses. Keep documents, medicines and a charged phone ready._
- **Spoken:** हा चाचणी संदेश आहे. कोणतीही कृती करू नका. ऑरेंज अलर्ट: के पश्चिम विभाग, अंधेरी पश्चिम येथे पाणी साचण्याची शक्यता. हा इशारा उद्या मध्यरात्रीपर्यंत लागू आहे. सखल रस्ते, सबवे आणि भुयारी मार्ग टाळा. महत्त्वाची कागदपत्रे, औषधे आणि चार्ज केलेला फोन तयार ठेवा. हवामान विभाग आणि महानगरपालिकेच्या अधिकृत सूचनांचे पालन करा. आपत्कालीन परिस्थितीत एक एक दोन वर फोन करा.
- **Card:** भुयारी मार्ग टाळा · कागदपत्रे तयार ठेवा

### alert · flood · red · trust low

- **Headline:** रेड अलर्ट: के/पश्चिम विभाग (अंधेरी पश्चिम) येथे पाणी साचण्याची शक्यता  
  _Red alert: flooding likely in ward K/West (Andheri West)_
- **Until:** मंगळवार 19 ऑगस्ट, मध्यरात्री पर्यंत  
  _Until midnight, Tuesday 19 August_
- **Instruction:** घरात पाणी शिरू लागल्यास माणसे, कागदपत्रे आणि औषधे वरच्या मजल्यावर किंवा जवळच्या निवारा केंद्रात न्या. पुराच्या पाण्यातून चालू नका किंवा गाडी चालवू नका.  
  _If water starts to enter, move people, documents and medicines to a higher floor or the nearest shelter. Do not walk or drive through flood water._
- **Spoken:** हा चाचणी संदेश आहे. कोणतीही कृती करू नका. रेड अलर्ट: के पश्चिम विभाग, अंधेरी पश्चिम येथे पाणी साचण्याची शक्यता. हा इशारा उद्या मध्यरात्रीपर्यंत लागू आहे. घरात पाणी शिरू लागल्यास माणसे, कागदपत्रे आणि औषधे वरच्या मजल्यावर किंवा जवळच्या निवारा केंद्रात न्या. पुराच्या पाण्यातून चालू नका किंवा गाडी चालवू नका. हवामान अंदाजांमध्ये तफावत आहे, त्यामुळे परिस्थिती बदलू शकते. हवामान विभाग आणि महानगरपालिकेच्या अधिकृत सूचनांचे पालन करा. आपत्कालीन परिस्थितीत एक एक दोन वर फोन करा.
- **Card:** वरच्या मजल्यावर जा · पाण्यातून चालू नका

### alert · heat · orange · trust medium

- **Headline:** ऑरेंज अलर्ट: के/पश्चिम विभाग (अंधेरी पश्चिम) येथे धोकादायक उष्णता  
  _Orange alert: dangerous heat in ward K/West (Andheri West)_
- **Until:** मंगळवार 19 ऑगस्ट, मध्यरात्री पर्यंत  
  _Until midnight, Tuesday 19 August_
- **Instruction:** दुपारी 12 ते 4 या वेळेत बाहेरचे काम टाळा. वारंवार पाणी प्या. वयस्कर शेजाऱ्यांची विचारपूस करा.  
  _Avoid outdoor work from 12:00 to 16:00. Drink water often. Check on elderly neighbours._
- **Spoken:** हा चाचणी संदेश आहे. कोणतीही कृती करू नका. ऑरेंज अलर्ट: के पश्चिम विभाग, अंधेरी पश्चिम येथे धोकादायक उष्णता. हा इशारा उद्या मध्यरात्रीपर्यंत लागू आहे. दुपारी बारा ते चार या वेळेत बाहेरचे काम टाळा. वारंवार पाणी प्या. वयस्कर शेजाऱ्यांची विचारपूस करा. हवामान विभाग आणि महानगरपालिकेच्या अधिकृत सूचनांचे पालन करा. आपत्कालीन परिस्थितीत एक एक दोन वर फोन करा.
- **Card:** दुपारचे ऊन टाळा · वारंवार पाणी प्या

### alert · heat · red · trust medium

- **Headline:** रेड अलर्ट: के/पश्चिम विभाग (अंधेरी पश्चिम) येथे धोकादायक उष्णता  
  _Red alert: dangerous heat in ward K/West (Andheri West)_
- **Until:** मंगळवार 19 ऑगस्ट, मध्यरात्री पर्यंत  
  _Until midnight, Tuesday 19 August_
- **Instruction:** सकाळी 11 ते संध्याकाळी 5 या वेळेत घरात किंवा सावलीत राहा आणि वारंवार पाणी प्या. चक्कर येणे, गोंधळल्यासारखे वाटणे किंवा त्वचा गरम व कोरडी पडल्यास त्वरित वैद्यकीय मदत घ्या.  
  _Stay indoors or in shade from 11:00 to 17:00 and drink water often. Seek medical help for dizziness, confusion or hot, dry skin._
- **Spoken:** हा चाचणी संदेश आहे. कोणतीही कृती करू नका. रेड अलर्ट: के पश्चिम विभाग, अंधेरी पश्चिम येथे धोकादायक उष्णता. हा इशारा उद्या मध्यरात्रीपर्यंत लागू आहे. सकाळी अकरा ते संध्याकाळी पाच या वेळेत घरात किंवा सावलीत राहा आणि वारंवार पाणी प्या. चक्कर येणे, गोंधळल्यासारखे वाटणे किंवा त्वचा गरम व कोरडी पडल्यास त्वरित वैद्यकीय मदत घ्या. हवामान विभाग आणि महानगरपालिकेच्या अधिकृत सूचनांचे पालन करा. आपत्कालीन परिस्थितीत एक एक दोन वर फोन करा.
- **Card:** सावलीत राहा · वारंवार पाणी प्या · चक्कर आल्यास डॉक्टर

### update · flood · red · trust high

- **Headline:** सुधारित रेड अलर्ट: के/पश्चिम विभाग (अंधेरी पश्चिम) येथे पाणी साचण्याची शक्यता  
  _Updated Red alert: flooding likely in ward K/West (Andheri West)_
- **Until:** मंगळवार 19 ऑगस्ट, मध्यरात्री पर्यंत  
  _Until midnight, Tuesday 19 August_
- **Instruction:** घरात पाणी शिरू लागल्यास माणसे, कागदपत्रे आणि औषधे वरच्या मजल्यावर किंवा जवळच्या निवारा केंद्रात न्या. पुराच्या पाण्यातून चालू नका किंवा गाडी चालवू नका.  
  _If water starts to enter, move people, documents and medicines to a higher floor or the nearest shelter. Do not walk or drive through flood water._
- **Spoken:** हा चाचणी संदेश आहे. कोणतीही कृती करू नका. सुधारित रेड अलर्ट: के पश्चिम विभाग, अंधेरी पश्चिम येथे पाणी साचण्याची शक्यता. हा इशारा उद्या मध्यरात्रीपर्यंत लागू आहे. घरात पाणी शिरू लागल्यास माणसे, कागदपत्रे आणि औषधे वरच्या मजल्यावर किंवा जवळच्या निवारा केंद्रात न्या. पुराच्या पाण्यातून चालू नका किंवा गाडी चालवू नका. हवामान विभाग आणि महानगरपालिकेच्या अधिकृत सूचनांचे पालन करा. आपत्कालीन परिस्थितीत एक एक दोन वर फोन करा.
- **Card:** वरच्या मजल्यावर जा · पाण्यातून चालू नका

### cancel · flood · orange · trust high

- **Headline:** के/पश्चिम विभाग (अंधेरी पश्चिम) साठी पाणी साचण्याचा इशारा संपला  
  _Flood alert for ward K/West (Andheri West) has ended_
- **Instruction:** या विभागासाठी आधी दिलेला इशारा संपला आहे. पुढील सूचनांकडे लक्ष ठेवा.  
  _The earlier alert for this ward has ended. Keep watching for new updates._
- **Spoken:** हा चाचणी संदेश आहे. कोणतीही कृती करू नका. के पश्चिम विभाग, अंधेरी पश्चिम साठी पाणी साचण्याचा इशारा संपला. या विभागासाठी आधी दिलेला इशारा संपला आहे. पुढील सूचनांकडे लक्ष ठेवा. हवामान विभाग आणि महानगरपालिकेच्या अधिकृत सूचनांचे पालन करा. आपत्कालीन परिस्थितीत एक एक दोन वर फोन करा.
- **Card:** इशारा संपला

## Sign-off

Once the changes are in the template file, the reviewer's name is recorded with
`python -m alerts.render --sign-off mr --reviewer "NAME"`.
