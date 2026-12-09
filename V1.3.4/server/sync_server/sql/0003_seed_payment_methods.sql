-- Initialisation des méthodes de paiement de référence.
-- Migration idempotente : ne crée pas de doublons si les codes existent déjà.

INSERT INTO
    payment_methods (
        id,
        code,
        libelle,
        is_cash,
        is_active
    )
VALUES (1, 'ESPECES', 'Espèces', 1, 1),
    (
        2,
        'MOBILE_MONEY',
        'Mobile Money',
        0,
        1
    ),
    (
        3,
        'CARTE',
        'Carte bancaire',
        0,
        1
    ),
    (
        4,
        'VIREMENT',
        'Virement bancaire',
        0,
        1
    ),
    (5, 'AUTRE', 'Autre', 0, 1) ON CONFLICT (code) DO NOTHING;