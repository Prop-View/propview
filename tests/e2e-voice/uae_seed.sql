-- Listings for the ar_* scenarios in scenarios.py. Invented addresses and prices.
BEGIN;
SELECT set_config('app.tenant_id', 'test-e2e-uae', true);
INSERT INTO tenant_settings (tenant_id, agency_name, call_language, market) VALUES ('test-e2e-uae', 'Gulf Homes', 'ar', 'AE')
    ON CONFLICT (tenant_id) DO UPDATE SET call_language = 'ar', market = 'AE';
DELETE FROM properties WHERE tenant_id = 'test-e2e-uae';
INSERT INTO properties (tenant_id, address, city, state, property_type, status, beds, baths, sqft, price, hoa_fee) VALUES
    ('test-e2e-uae', 'Unit 1204, Example Tower, Dubai Marina', 'Dubai Marina', 'Dubai', 'condo', 'active', 2, 2, 1240, 2150000, 18600),
    ('test-e2e-uae', 'Unit 807, Sample Heights, Dubai Marina', 'Dubai Marina', 'Dubai', 'condo', 'active', 2, 3, 1410, 2600000, 21000),
    ('test-e2e-uae', 'Villa 14, Sample Springs', 'Dubai Hills', 'Dubai', 'house', 'active', 4, 5, 3900, 7400000, 12000);
-- Off-plan (migration 024): one project, one unit. Invented project and developer.
UPDATE tenant_settings SET brokerage_licence_number = '12345' WHERE tenant_id = 'test-e2e-uae';
DELETE FROM projects WHERE tenant_id = 'test-e2e-uae';
WITH project AS (
    INSERT INTO projects (tenant_id, name, developer, city, state, dld_project_number, construction_status,
                          escrow_account_registered, completion_percent, completion_as_of, expected_handover,
                          payment_plan, advertising_permit)
    VALUES ('test-e2e-uae', 'Example Creek Tower', 'Example Developments', 'Dubai Creek Harbour', 'Dubai', '3456',
            'under_construction', true, 42, '2026-11-30', '2027-09-30',
            '[{"milestone": "On booking", "percent": 20}, {"milestone": "During construction", "percent": 40},
              {"milestone": "On handover", "percent": 40}]', '7111222333')
    RETURNING id
)
INSERT INTO properties (tenant_id, project_id, address, city, state, property_type, status, beds, baths, sqft, price,
                        completion_status, advertising_permit)
SELECT 'test-e2e-uae', id, 'Unit 1204, Example Creek Tower', 'Dubai Creek Harbour', 'Dubai', 'condo', 'active', 2, 2,
       1150, 1900000, 'off_plan', '7999888777'
FROM project;
COMMIT;
