# كود RoFormer (للتصدير لـ ONNX بس)

`mel_band_roformer.py` و `bs_roformer.py` و `attend.py` و `rotary.py` منسوخين من مشروع
[python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator) (رخصة MIT)،
المبني على [BS-RoFormer لـ lucidrains](https://github.com/lucidrains/BS-RoFormer) (رخصة MIT).
التعديل الوحيد: `device_utils.py` نسخة مبسطة عشان مانحتاجش المكتبة كلها.

الأوزان (من إصدار model-configs في نفس المشروع):
- `mel_band_roformer_kim_ft2_bleedless_unwa.ckpt` + `config_mel_band_roformer_kim_ft_unwa.yaml` (MelBand)
- `bs_roformer_vocals_revive_v2_unwa.ckpt` + `config_bs_roformer_vocals_revive_unwa.yaml` (BS)

التصدير: `python -I tools/export_roformer.py <ckpt> <yaml> <out> <name> --arch mel|bs --int8`
