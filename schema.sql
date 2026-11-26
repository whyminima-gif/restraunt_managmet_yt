-- Reference schema (restaurant_management.py also creates this automatically on first run)
CREATE DATABASE IF NOT EXISTS restaurant_db;
USE restaurant_db;

CREATE TABLE IF NOT EXISTS admin (
    username      VARCHAR(30) PRIMARY KEY,
    password_hash CHAR(64)    NOT NULL
);

CREATE TABLE IF NOT EXISTS menu (
    item_id   INT AUTO_INCREMENT PRIMARY KEY,
    name      VARCHAR(50)  NOT NULL UNIQUE,
    category  VARCHAR(30)  NOT NULL,
    price     DECIMAL(8,2) NOT NULL CHECK (price > 0),
    available BOOLEAN      NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS orders (
    order_id   INT AUTO_INCREMENT PRIMARY KEY,
    table_no   INT           NOT NULL CHECK (table_no > 0),
    order_time DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    subtotal   DECIMAL(10,2) NOT NULL,
    gst        DECIMAL(10,2) NOT NULL,
    total      DECIMAL(10,2) NOT NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id        INT AUTO_INCREMENT PRIMARY KEY,
    order_id  INT          NOT NULL,
    item_id   INT          NULL,
    item_name VARCHAR(50)  NOT NULL,   -- snapshot, survives menu deletion
    qty       INT          NOT NULL CHECK (qty > 0),
    price     DECIMAL(8,2) NOT NULL,   -- snapshot of price at order time
    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE,
    FOREIGN KEY (item_id)  REFERENCES menu(item_id)    ON DELETE SET NULL
);
