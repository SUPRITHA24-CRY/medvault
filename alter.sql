USE hospital_db;

-- MySQL does not support ALTER TABLE ... ADD COLUMN IF NOT EXISTS.
-- Check information_schema first so this migration remains safe to rerun.
SET @medvault_ddl = IF(
  (SELECT COUNT(*) FROM information_schema.columns
   WHERE table_schema = DATABASE() AND table_name = 'medical_records'
     AND column_name = 'appointment_id') = 0,
  'ALTER TABLE medical_records ADD COLUMN appointment_id INT NULL UNIQUE',
  'SELECT 1'
);
PREPARE medvault_stmt FROM @medvault_ddl;
EXECUTE medvault_stmt;
DEALLOCATE PREPARE medvault_stmt;

SET @medvault_ddl = IF(
  (SELECT COUNT(*) FROM information_schema.columns
   WHERE table_schema = DATABASE() AND table_name = 'doctors'
     AND column_name = 'license_number') = 0,
  'ALTER TABLE doctors ADD COLUMN license_number VARCHAR(50) NULL UNIQUE',
  'SELECT 1'
);
PREPARE medvault_stmt FROM @medvault_ddl;
EXECUTE medvault_stmt;
DEALLOCATE PREPARE medvault_stmt;

SET @medvault_ddl = IF(
  (SELECT COUNT(*) FROM information_schema.columns
   WHERE table_schema = DATABASE() AND table_name = 'doctors'
     AND column_name = 'password') = 0,
  'ALTER TABLE doctors ADD COLUMN password VARCHAR(255) NULL',
  'SELECT 1'
);
PREPARE medvault_stmt FROM @medvault_ddl;
EXECUTE medvault_stmt;
DEALLOCATE PREPARE medvault_stmt;

SET @medvault_ddl = IF(
  (SELECT COUNT(*) FROM information_schema.columns
   WHERE table_schema = DATABASE() AND table_name = 'patients'
     AND column_name = 'email') = 0,
  'ALTER TABLE patients ADD COLUMN email VARCHAR(100) NULL UNIQUE',
  'SELECT 1'
);
PREPARE medvault_stmt FROM @medvault_ddl;
EXECUTE medvault_stmt;
DEALLOCATE PREPARE medvault_stmt;

SET @medvault_ddl = IF(
  (SELECT COUNT(*) FROM information_schema.columns
   WHERE table_schema = DATABASE() AND table_name = 'patients'
     AND column_name = 'password') = 0,
  'ALTER TABLE patients ADD COLUMN password VARCHAR(255) NULL',
  'SELECT 1'
);
PREPARE medvault_stmt FROM @medvault_ddl;
EXECUTE medvault_stmt;
DEALLOCATE PREPARE medvault_stmt;

CREATE TABLE IF NOT EXISTS notifications (
    notification_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    patient_id      INT NOT NULL,
    category        VARCHAR(32) NOT NULL,
    message         VARCHAR(500) NOT NULL,
    appointment_id  INT NULL,
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    read_at         DATETIME NULL,
    INDEX idx_notifications_patient_read (patient_id, read_at, created_at),
    FOREIGN KEY (patient_id) REFERENCES patients(patient_id) ON DELETE CASCADE,
    FOREIGN KEY (appointment_id) REFERENCES appointments(appointment_id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    audit_log_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    actor_role   VARCHAR(20) NOT NULL,
    actor_id     INT NULL,
    action       VARCHAR(64) NOT NULL,
    resource_type VARCHAR(32) NOT NULL,
    resource_id  VARCHAR(64) NOT NULL,
    details      JSON NULL,
    created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_audit_resource (resource_type, resource_id, created_at),
    INDEX idx_audit_actor (actor_role, actor_id, created_at)
);

CREATE TABLE IF NOT EXISTS payment_transactions (
    payment_transaction_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    bill_id                 INT NOT NULL,
    patient_id              INT NOT NULL,
    razorpay_order_id       VARCHAR(64) NOT NULL UNIQUE,
    razorpay_payment_id     VARCHAR(64) NULL UNIQUE,
    amount_paise            INT NOT NULL,
    status                  ENUM('Pending', 'Captured', 'Failed') NOT NULL DEFAULT 'Pending',
    created_at              DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at              DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_payment_patient (patient_id, created_at),
    FOREIGN KEY (bill_id) REFERENCES billing(bill_id) ON DELETE CASCADE,
    FOREIGN KEY (patient_id) REFERENCES patients(patient_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS appointment_reminders (
    appointment_id INT PRIMARY KEY,
    created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (appointment_id) REFERENCES appointments(appointment_id) ON DELETE CASCADE
);
