"""只读外部服务适配器（P1 唐独彪 负责，Mock-First）。

所有适配器返回的数据必须统一携带证据溯源字段：
  source_id / observed_at / expires_at / mode="MOCK"
见 base.py 中的 Evidence 契约。
"""
