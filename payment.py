"""Card-readiness guidance. Takes only categorical answers, never card numbers, CVV or OTP.

Source levels: 'oracle' = stated in Oracle docs we read; 'reported' = not in the Oracle pages
we could read (third-party / search-result reports); 'practical' = our own suggestion.
"""
KINDS = ('credit', 'debit', 'prepaid', 'virtual', 'disposable')
HOLD_USD = {'signup': 1, 'payg_upgrade': 100}                       # oracle: Billing > Account Upgrades
SUGGESTED_BALANCE_VND = {'signup': 100_000, 'payg_upgrade': 3_000_000}  # practical buffer, not Oracle's

REMINDERS = [
    ('Dùng thẻ vật lý chính chủ (tên, địa chỉ khớp thông tin đăng ký); Oracle không nêu quy tắc khớp tên, nhưng thẻ của người khác dễ bị ngân hàng chặn và trái nguyên tắc chính chủ của công cụ.', 'practical'),
    ('Bật thanh toán trực tuyến/quốc tế (3-D Secure) và kiểm tra hạn mức giao dịch với ngân hàng trước khi đăng ký.', 'practical'),
    ('Khoản tạm giữ là ủy quyền, không phải phí. Oracle đảo ngay phía Oracle; ngân hàng quyết định khi nào tiền khả dụng trở lại (Oracle không nêu số ngày).', 'oracle'),
    ('Mỗi email chỉ tạo một tài khoản Oracle; không thử lại nhiều lần hay tạo nhiều tài khoản.', 'oracle'),
    ('Không nhập số thẻ, CVV, OTP vào công cụ này, chỉ nhập trên trang Oracle chính thức.', 'practical'),
]


def assess(kind, pin_required=False):
    if kind not in KINDS: raise ValueError('kind must be one of: ' + ', '.join(KINDS))
    if kind == 'credit':
        verdict, why = 'ok', [('Thẻ tín dụng vật lý Visa/Mastercard là lựa chọn phù hợp nhất; Oracle dùng thẻ tín dụng để xác minh.', 'oracle')]
    elif kind == 'debit' and pin_required:
        verdict, why = 'avoid', [('Thẻ debit yêu cầu PIN không dùng được: Oracle chỉ nhận debit có logo lớn và không yêu cầu PIN.', 'oracle')]
    elif kind == 'debit':
        verdict, why = 'conditional', [('Debit có logo Visa/Mastercard và không yêu cầu PIN dùng được để đăng ký.', 'oracle'),
                                       ('Ngân hàng vẫn có thể từ chối giao dịch quốc tế; nếu có thẻ tín dụng, hãy ưu tiên thẻ tín dụng.', 'practical')]
    elif kind == 'prepaid':
        verdict, why = 'avoid', [('Thẻ trả trước bị chặn theo hướng dẫn Oracle Learn (chưa đọc trực tiếp trang này; các trang đăng ký đã đọc không nhắc tới).', 'reported')]
    else:
        verdict, why = 'avoid', [('Thẻ %s không được nêu trong các trang Oracle đã đọc, nhưng nhiều nguồn báo bị từ chối; không nên dùng.' % ('ảo' if kind == 'virtual' else 'dùng một lần'), 'reported')]
    return {'verdict': verdict,
            'reasons': [{'text': t, 'source': s} for t, s in why],
            'reminders': [{'text': t, 'source': s} for t, s in REMINDERS],
            'holds_usd': HOLD_USD, 'suggested_balance_vnd': SUGGESTED_BALANCE_VND,
            'note': 'Danh sách ngân hàng "dễ được chấp nhận" không có nguồn chính thức nên không được đưa vào; thông báo cuối cùng thuộc về Oracle và ngân hàng phát hành.'}
