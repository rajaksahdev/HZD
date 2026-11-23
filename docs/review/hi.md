# Review sheet: हिन्दी (hi)

Templates `alerts/templates/hi.toml` and `wards.toml`, SHA-256 `0d29586a7138a038`. Status: not reviewed.

Please check each line: is the meaning the same as the English, is it plain and calm, would someone in Mumbai say it this way, are the ward and area names right? Write your changes in the last column. Words in {braces} are filled in automatically; keep them. Spoken lines are read aloud by a computer voice, so numbers are written as words.

Please also listen to the voice: `python -m alerts.render --samples --audio` writes every message below as a WAV file in `data/alerts/samples/`. Note any word that is hard to make out, above all the alert level; it can be said differently from how it is written.

| Key | English | Current | Change to |
|---|---|---|---|
| `actions.ALL_CLEAR.text` | The earlier alert for this ward has ended. Keep watching for new updates. | इस वार्ड के लिए पहले जारी अलर्ट समाप्त हो गया है। आगे की सूचनाओं पर ध्यान रखें। | |
| `actions.FLOOD_AVOID_LOW_ROADS.text` | Avoid low-lying roads, subways and underpasses. Keep documents, medicines and a charged phone ready. | निचली सड़कों, सबवे और अंडरपास से बचें। ज़रूरी कागज़ात, दवाइयाँ और चार्ज किया हुआ फ़ोन तैयार रखें। | |
| `actions.FLOOD_MOVE_UP.text` | If water starts to enter, move people, documents and medicines to a higher floor or the nearest shelter. Do not walk or drive through flood water. | अगर घर में पानी घुसने लगे, तो लोगों, कागज़ात और दवाइयों को ऊपरी मंज़िल या नज़दीकी आश्रय स्थल पर ले जाएँ। बाढ़ के पानी में पैदल न चलें और गाड़ी न चलाएँ। | |
| `actions.HEAT_LIMIT_SUN.spoken` | Avoid outdoor work from noon to four in the afternoon. Drink water often. Check on elderly neighbours. | दोपहर बारह से चार बजे तक बाहर काम करने से बचें। बार-बार पानी पिएँ। बुज़ुर्ग पड़ोसियों का हाल पूछते रहें। | |
| `actions.HEAT_LIMIT_SUN.text` | Avoid outdoor work from 12:00 to 16:00. Drink water often. Check on elderly neighbours. | दोपहर 12 से 4 बजे तक बाहर काम करने से बचें। बार-बार पानी पिएँ। बुज़ुर्ग पड़ोसियों का हाल पूछते रहें। | |
| `actions.HEAT_STAY_COOL.spoken` | Stay indoors or in shade from eleven in the morning to five in the evening, and drink water often. Seek medical help for dizziness, confusion or hot, dry skin. | सुबह ग्यारह से शाम पाँच बजे तक घर के अंदर या छाँव में रहें और बार-बार पानी पिएँ। चक्कर, घबराहट या गर्म और सूखी त्वचा होने पर तुरंत डॉक्टर की मदद लें। | |
| `actions.HEAT_STAY_COOL.text` | Stay indoors or in shade from 11:00 to 17:00 and drink water often. Seek medical help for dizziness, confusion or hot, dry skin. | सुबह 11 से शाम 5 बजे तक घर के अंदर या छाँव में रहें और बार-बार पानी पिएँ। चक्कर, घबराहट या गर्म और सूखी त्वचा होने पर तुरंत डॉक्टर की मदद लें। | |
| `events.flood` | Urban flooding | जलभराव | |
| `events.heat` | Heat stress | अत्यधिक गर्मी | |
| `headline.alert_flood` | {level}: flooding likely in ward {place} | {level}: {place} में जलभराव की आशंका | |
| `headline.alert_heat` | {level}: dangerous heat in ward {place} | {level}: {place} में खतरनाक गर्मी | |
| `headline.cancel_flood` | Flood alert for ward {place} has ended | {place} के लिए जलभराव का अलर्ट समाप्त | |
| `headline.cancel_heat` | Heat alert for ward {place} has ended | {place} के लिए गर्मी का अलर्ट समाप्त | |
| `headline.update_flood` | Updated {level}: flooding likely in ward {place} | अपडेट, {level}: {place} में जलभराव की आशंका | |
| `headline.update_heat` | Updated {level}: dangerous heat in ward {place} | अपडेट, {level}: {place} में खतरनाक गर्मी | |
| `levels.ended` | Alert ended | अलर्ट समाप्त | |
| `levels.orange` | Orange alert | ऑरेंज अलर्ट | |
| `levels.red` | Red alert | रेड अलर्ट | |
| `levels.yellow` | Yellow alert | येलो अलर्ट | |
| `pictograms.all_clear` | Alert ended | अलर्ट समाप्त | |
| `pictograms.avoid_noon` | Avoid the midday sun | दोपहर की धूप से बचें | |
| `pictograms.doctor` | Dizzy? Get medical help | चक्कर आए तो डॉक्टर | |
| `pictograms.move_up` | Move to a higher floor | ऊपरी मंज़िल पर जाएँ | |
| `pictograms.no_underpass` | Avoid underpasses | अंडरपास से बचें | |
| `pictograms.no_wading` | Don't walk through water | पानी में न चलें | |
| `pictograms.ready_bag` | Keep documents ready | कागज़ात तैयार रखें | |
| `pictograms.shade` | Stay in the shade | छाँव में रहें | |
| `pictograms.water` | Drink water often | बार-बार पानी पिएँ | |
| `text.emergency` | Emergency 112 · BMC disaster helpline 1916 | आपातकाल 112 · BMC आपदा हेल्पलाइन 1916 | |
| `text.emergency_spoken` | In an emergency, call one one two. | आपात स्थिति में एक एक दो पर फ़ोन करें। | |
| `text.low_trust` | The forecast models disagree, so this may change. | मौसम के पूर्वानुमानों में मतभेद है, इसलिए स्थिति बदल सकती है। | |
| `text.official` | HazardLens is a prototype. Follow official IMD and BMC instructions. | HazardLens एक प्रोटोटाइप है। IMD और BMC के आधिकारिक निर्देशों का पालन करें। | |
| `text.official_spoken` | Follow official instructions from the weather department and the municipal corporation. | मौसम विभाग और महानगरपालिका के आधिकारिक निर्देशों का पालन करें। | |
| `text.test` | TEST message. Take no action. | परीक्षण संदेश। कोई कार्रवाई न करें। | |
| `text.test_spoken` | This is a test message. Take no action. | यह एक परीक्षण संदेश है। कोई कार्रवाई न करें। | |
| `text.unreviewed` | Translation not yet checked by a native speaker. | इस अनुवाद की जाँच अभी किसी मूल वक्ता ने नहीं की है। | |
| `text.until` | Until {time}, {date} | {date}, {time} तक | |
| `text.until_spoken` | The alert holds {when}. | यह चेतावनी {when} लागू है। | |
| `time.date` | {weekday} {day} {month} | {weekday} {day} {month} | |
| `time.midnight` | midnight | आधी रात | |
| `time.months` | January, February, March, April, May, June, July, August, September, October, November, December | जनवरी, फ़रवरी, मार्च, अप्रैल, मई, जून, जुलाई, अगस्त, सितंबर, अक्टूबर, नवंबर, दिसंबर | |
| `time.on_weekday` | on {weekday} | {weekday} | |
| `time.parts.afternoon` | afternoon | दोपहर | |
| `time.parts.evening` | evening | शाम | |
| `time.parts.midnight` | midnight | आधी रात | |
| `time.parts.morning` | morning | सुबह | |
| `time.parts.night` | night | रात | |
| `time.spoken` | until {part} {day} | {day} {part} तक | |
| `time.today` | today | आज | |
| `time.tomorrow` | tomorrow | कल | |
| `time.weekdays` | Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday | सोमवार, मंगलवार, बुधवार, गुरुवार, शुक्रवार, शनिवार, रविवार | |

## Ward and area names

| Ward | English | Current | Change to |
|---|---|---|---|
| A | A (Colaba) | ए वार्ड (कोलाबा) | |
| B | B (Dongri) | बी वार्ड (डोंगरी) | |
| C | C (Bhuleshwar) | सी वार्ड (भुलेश्वर) | |
| D | D (Grant Road) | डी वार्ड (ग्रांट रोड) | |
| E | E (Byculla) | ई वार्ड (भायखला) | |
| F-N | F/North (Matunga) | एफ/उत्तर वार्ड (माटुंगा) | |
| F-S | F/South (Parel) | एफ/दक्षिण वार्ड (परेल) | |
| G-N | G/North (Dadar) | जी/उत्तर वार्ड (दादर) | |
| G-S | G/South (Worli) | जी/दक्षिण वार्ड (वर्ली) | |
| H-E | H/East (Bandra East) | एच/पूर्व वार्ड (बांद्रा पूर्व) | |
| H-W | H/West (Bandra West) | एच/पश्चिम वार्ड (बांद्रा पश्चिम) | |
| K-E | K/East (Andheri East) | के/पूर्व वार्ड (अंधेरी पूर्व) | |
| K-W | K/West (Andheri West) | के/पश्चिम वार्ड (अंधेरी पश्चिम) | |
| L | L (Kurla) | एल वार्ड (कुर्ला) | |
| M-E | M/East (Govandi) | एम/पूर्व वार्ड (गोवंडी) | |
| M-W | M/West (Chembur) | एम/पश्चिम वार्ड (चेंबूर) | |
| N | N (Ghatkopar) | एन वार्ड (घाटकोपर) | |
| P-N | P/North (Malad) | पी/उत्तर वार्ड (मलाड) | |
| P-S | P/South (Goregaon) | पी/दक्षिण वार्ड (गोरेगाँव) | |
| R-C | R/Central (Borivali) | आर/मध्य वार्ड (बोरीवली) | |
| R-N | R/North (Dahisar) | आर/उत्तर वार्ड (दहिसर) | |
| R-S | R/South (Kandivali) | आर/दक्षिण वार्ड (कांदिवली) | |
| S | S (Bhandup) | एस वार्ड (भांडुप) | |
| T | T (Mulund) | टी वार्ड (मुलुंड) | |

## Whole messages

### alert · flood · orange · trust high

- **Headline:** ऑरेंज अलर्ट: के/पश्चिम वार्ड (अंधेरी पश्चिम) में जलभराव की आशंका  
  _Orange alert: flooding likely in ward K/West (Andheri West)_
- **Until:** मंगलवार 19 अगस्त, आधी रात तक  
  _Until midnight, Tuesday 19 August_
- **Instruction:** निचली सड़कों, सबवे और अंडरपास से बचें। ज़रूरी कागज़ात, दवाइयाँ और चार्ज किया हुआ फ़ोन तैयार रखें।  
  _Avoid low-lying roads, subways and underpasses. Keep documents, medicines and a charged phone ready._
- **Spoken:** यह एक परीक्षण संदेश है। कोई कार्रवाई न करें। ऑरेंज अलर्ट: के पश्चिम वार्ड, अंधेरी पश्चिम में जलभराव की आशंका। यह चेतावनी कल आधी रात तक लागू है। निचली सड़कों, सबवे और अंडरपास से बचें। ज़रूरी कागज़ात, दवाइयाँ और चार्ज किया हुआ फ़ोन तैयार रखें। मौसम विभाग और महानगरपालिका के आधिकारिक निर्देशों का पालन करें। आपात स्थिति में एक एक दो पर फ़ोन करें।
- **Card:** अंडरपास से बचें · कागज़ात तैयार रखें

### alert · flood · red · trust low

- **Headline:** रेड अलर्ट: के/पश्चिम वार्ड (अंधेरी पश्चिम) में जलभराव की आशंका  
  _Red alert: flooding likely in ward K/West (Andheri West)_
- **Until:** मंगलवार 19 अगस्त, आधी रात तक  
  _Until midnight, Tuesday 19 August_
- **Instruction:** अगर घर में पानी घुसने लगे, तो लोगों, कागज़ात और दवाइयों को ऊपरी मंज़िल या नज़दीकी आश्रय स्थल पर ले जाएँ। बाढ़ के पानी में पैदल न चलें और गाड़ी न चलाएँ।  
  _If water starts to enter, move people, documents and medicines to a higher floor or the nearest shelter. Do not walk or drive through flood water._
- **Spoken:** यह एक परीक्षण संदेश है। कोई कार्रवाई न करें। रेड अलर्ट: के पश्चिम वार्ड, अंधेरी पश्चिम में जलभराव की आशंका। यह चेतावनी कल आधी रात तक लागू है। अगर घर में पानी घुसने लगे, तो लोगों, कागज़ात और दवाइयों को ऊपरी मंज़िल या नज़दीकी आश्रय स्थल पर ले जाएँ। बाढ़ के पानी में पैदल न चलें और गाड़ी न चलाएँ। मौसम के पूर्वानुमानों में मतभेद है, इसलिए स्थिति बदल सकती है। मौसम विभाग और महानगरपालिका के आधिकारिक निर्देशों का पालन करें। आपात स्थिति में एक एक दो पर फ़ोन करें।
- **Card:** ऊपरी मंज़िल पर जाएँ · पानी में न चलें

### alert · heat · orange · trust medium

- **Headline:** ऑरेंज अलर्ट: के/पश्चिम वार्ड (अंधेरी पश्चिम) में खतरनाक गर्मी  
  _Orange alert: dangerous heat in ward K/West (Andheri West)_
- **Until:** मंगलवार 19 अगस्त, आधी रात तक  
  _Until midnight, Tuesday 19 August_
- **Instruction:** दोपहर 12 से 4 बजे तक बाहर काम करने से बचें। बार-बार पानी पिएँ। बुज़ुर्ग पड़ोसियों का हाल पूछते रहें।  
  _Avoid outdoor work from 12:00 to 16:00. Drink water often. Check on elderly neighbours._
- **Spoken:** यह एक परीक्षण संदेश है। कोई कार्रवाई न करें। ऑरेंज अलर्ट: के पश्चिम वार्ड, अंधेरी पश्चिम में खतरनाक गर्मी। यह चेतावनी कल आधी रात तक लागू है। दोपहर बारह से चार बजे तक बाहर काम करने से बचें। बार-बार पानी पिएँ। बुज़ुर्ग पड़ोसियों का हाल पूछते रहें। मौसम विभाग और महानगरपालिका के आधिकारिक निर्देशों का पालन करें। आपात स्थिति में एक एक दो पर फ़ोन करें।
- **Card:** दोपहर की धूप से बचें · बार-बार पानी पिएँ

### alert · heat · red · trust medium

- **Headline:** रेड अलर्ट: के/पश्चिम वार्ड (अंधेरी पश्चिम) में खतरनाक गर्मी  
  _Red alert: dangerous heat in ward K/West (Andheri West)_
- **Until:** मंगलवार 19 अगस्त, आधी रात तक  
  _Until midnight, Tuesday 19 August_
- **Instruction:** सुबह 11 से शाम 5 बजे तक घर के अंदर या छाँव में रहें और बार-बार पानी पिएँ। चक्कर, घबराहट या गर्म और सूखी त्वचा होने पर तुरंत डॉक्टर की मदद लें।  
  _Stay indoors or in shade from 11:00 to 17:00 and drink water often. Seek medical help for dizziness, confusion or hot, dry skin._
- **Spoken:** यह एक परीक्षण संदेश है। कोई कार्रवाई न करें। रेड अलर्ट: के पश्चिम वार्ड, अंधेरी पश्चिम में खतरनाक गर्मी। यह चेतावनी कल आधी रात तक लागू है। सुबह ग्यारह से शाम पाँच बजे तक घर के अंदर या छाँव में रहें और बार-बार पानी पिएँ। चक्कर, घबराहट या गर्म और सूखी त्वचा होने पर तुरंत डॉक्टर की मदद लें। मौसम विभाग और महानगरपालिका के आधिकारिक निर्देशों का पालन करें। आपात स्थिति में एक एक दो पर फ़ोन करें।
- **Card:** छाँव में रहें · बार-बार पानी पिएँ · चक्कर आए तो डॉक्टर

### update · flood · red · trust high

- **Headline:** अपडेट, रेड अलर्ट: के/पश्चिम वार्ड (अंधेरी पश्चिम) में जलभराव की आशंका  
  _Updated Red alert: flooding likely in ward K/West (Andheri West)_
- **Until:** मंगलवार 19 अगस्त, आधी रात तक  
  _Until midnight, Tuesday 19 August_
- **Instruction:** अगर घर में पानी घुसने लगे, तो लोगों, कागज़ात और दवाइयों को ऊपरी मंज़िल या नज़दीकी आश्रय स्थल पर ले जाएँ। बाढ़ के पानी में पैदल न चलें और गाड़ी न चलाएँ।  
  _If water starts to enter, move people, documents and medicines to a higher floor or the nearest shelter. Do not walk or drive through flood water._
- **Spoken:** यह एक परीक्षण संदेश है। कोई कार्रवाई न करें। अपडेट, रेड अलर्ट: के पश्चिम वार्ड, अंधेरी पश्चिम में जलभराव की आशंका। यह चेतावनी कल आधी रात तक लागू है। अगर घर में पानी घुसने लगे, तो लोगों, कागज़ात और दवाइयों को ऊपरी मंज़िल या नज़दीकी आश्रय स्थल पर ले जाएँ। बाढ़ के पानी में पैदल न चलें और गाड़ी न चलाएँ। मौसम विभाग और महानगरपालिका के आधिकारिक निर्देशों का पालन करें। आपात स्थिति में एक एक दो पर फ़ोन करें।
- **Card:** ऊपरी मंज़िल पर जाएँ · पानी में न चलें

### cancel · flood · orange · trust high

- **Headline:** के/पश्चिम वार्ड (अंधेरी पश्चिम) के लिए जलभराव का अलर्ट समाप्त  
  _Flood alert for ward K/West (Andheri West) has ended_
- **Instruction:** इस वार्ड के लिए पहले जारी अलर्ट समाप्त हो गया है। आगे की सूचनाओं पर ध्यान रखें।  
  _The earlier alert for this ward has ended. Keep watching for new updates._
- **Spoken:** यह एक परीक्षण संदेश है। कोई कार्रवाई न करें। के पश्चिम वार्ड, अंधेरी पश्चिम के लिए जलभराव का अलर्ट समाप्त। इस वार्ड के लिए पहले जारी अलर्ट समाप्त हो गया है। आगे की सूचनाओं पर ध्यान रखें। मौसम विभाग और महानगरपालिका के आधिकारिक निर्देशों का पालन करें। आपात स्थिति में एक एक दो पर फ़ोन करें।
- **Card:** अलर्ट समाप्त

## Sign-off

Once the changes are in the template file, the reviewer's name is recorded with
`python -m alerts.render --sign-off hi --reviewer "NAME"`.
