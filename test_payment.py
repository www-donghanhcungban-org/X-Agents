import unittest
import payment

class AssessTests(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(payment.assess('credit')['verdict'], 'ok')
        self.assertEqual(payment.assess('debit')['verdict'], 'conditional')
        self.assertEqual(payment.assess('debit', pin_required=True)['verdict'], 'avoid')
        for k in ('prepaid', 'virtual', 'disposable'): self.assertEqual(payment.assess(k)['verdict'], 'avoid')

    def test_unknown_kind(self):
        with self.assertRaises(ValueError): payment.assess('bitcoin')

    def test_sources_are_labelled_and_unverified_claims_not_presented_as_oracle(self):
        for k in ('prepaid', 'virtual', 'disposable'):
            self.assertEqual([r['source'] for r in payment.assess(k)['reasons']], ['reported'])
        self.assertEqual(payment.assess('debit', True)['reasons'][0]['source'], 'oracle')

    def test_holds_match_oracle_docs(self):
        self.assertEqual(payment.HOLD_USD, {'signup': 1, 'payg_upgrade': 100})

    def test_no_bank_rankings_and_no_card_data_fields(self):
        text = repr(payment.assess('credit')).lower()
        for bank in ('vietcombank', 'techcombank', 'acb', 'vpbank', 'bidv', 'hsbc'): self.assertNotIn(bank, text)
        import inspect
        self.assertEqual(list(inspect.signature(payment.assess).parameters), ['kind', 'pin_required'])

if __name__ == '__main__': unittest.main()
