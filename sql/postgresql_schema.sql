-- Generated from the executable SQLAlchemy schema. No user data or credentials.


CREATE TABLE accounts (
	account_id VARCHAR(32) NOT NULL,
	username VARCHAR(32) NOT NULL,
	password_hash VARCHAR(240) NOT NULL,
	role VARCHAR(12) NOT NULL,
	active BOOLEAN NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	totp_secret VARCHAR(300),
	totp_enabled BOOLEAN,
	totp_step INTEGER,
	PRIMARY KEY (account_id),
	CHECK (role IN ('admin','member')),
	UNIQUE (username)
)

;


CREATE TABLE application_settings (
	name VARCHAR(50) NOT NULL,
	value VARCHAR(300) NOT NULL,
	PRIMARY KEY (name)
)

;


CREATE TABLE auth_events (
	event_id SERIAL NOT NULL,
	ts FLOAT NOT NULL,
	kind VARCHAR(40) NOT NULL,
	username VARCHAR(64),
	ip VARCHAR(45),
	detail VARCHAR(200),
	PRIMARY KEY (event_id)
)

;


CREATE TABLE data_splits (
	split_id VARCHAR(100) NOT NULL,
	data_sha256 VARCHAR(64) NOT NULL,
	seed INTEGER,
	protocol VARCHAR(200),
	created_at VARCHAR(40),
	PRIMARY KEY (split_id)
)

;


CREATE TABLE genres (
	genre_id SERIAL NOT NULL,
	name VARCHAR(40) NOT NULL,
	PRIMARY KEY (genre_id),
	UNIQUE (name)
)

;


CREATE TABLE import_receipts (
	token_hash VARCHAR(64) NOT NULL,
	choices_hash VARCHAR(64) NOT NULL,
	result JSON NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (token_hash)
)

;


CREATE TABLE login_failures (
	failure_id SERIAL NOT NULL,
	username VARCHAR(64) NOT NULL,
	ip VARCHAR(45) NOT NULL,
	ts FLOAT NOT NULL,
	PRIMARY KEY (failure_id)
)

;

CREATE INDEX idx_login_failures_name ON login_failures (username, ts);
CREATE INDEX idx_login_failures_name_ip ON login_failures (username, ip, ts);


CREATE TABLE movies (
	movie_id SERIAL NOT NULL,
	title VARCHAR(300) NOT NULL,
	release_date VARCHAR(10),
	imdb_url VARCHAR(500),
	PRIMARY KEY (movie_id)
)

;


CREATE TABLE tag_sources (
	source VARCHAR(100) NOT NULL,
	PRIMARY KEY (source)
)

;


CREATE TABLE users (
	user_id SERIAL NOT NULL,
	age INTEGER,
	gender VARCHAR(8),
	occupation VARCHAR(80),
	PRIMARY KEY (user_id)
)

;


CREATE TABLE account_favorites (
	account_id VARCHAR(32) NOT NULL,
	movie_id INTEGER NOT NULL,
	liked BOOLEAN NOT NULL,
	updated_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (account_id, movie_id),
	FOREIGN KEY(account_id) REFERENCES accounts (account_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;


CREATE TABLE account_import_receipts (
	token_hash VARCHAR(64) NOT NULL,
	account_id VARCHAR(32) NOT NULL,
	choices_hash VARCHAR(64) NOT NULL,
	result JSON NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (token_hash),
	FOREIGN KEY(account_id) REFERENCES accounts (account_id)
)

;


CREATE TABLE account_records (
	record_id VARCHAR(40) NOT NULL,
	account_id VARCHAR(32) NOT NULL,
	douban_id VARCHAR(20),
	movie_id INTEGER,
	title VARCHAR(300) NOT NULL,
	original_title VARCHAR(300) NOT NULL,
	year INTEGER,
	genres JSON NOT NULL,
	status VARCHAR(12) NOT NULL,
	rating FLOAT,
	marked_at VARCHAR(10) NOT NULL,
	source VARCHAR(20) NOT NULL,
	updated_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (record_id),
	UNIQUE (account_id, douban_id),
	CHECK (rating IS NULL OR (rating >= 0.5 AND rating <= 5)),
	CHECK (status IN ('watched','wish','watching')),
	FOREIGN KEY(account_id) REFERENCES accounts (account_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;

CREATE INDEX idx_account_records_owner ON account_records (account_id, movie_id);


CREATE TABLE account_sessions (
	token_hash VARCHAR(64) NOT NULL,
	account_id VARCHAR(32),
	csrf VARCHAR(64) NOT NULL,
	expires FLOAT NOT NULL,
	idle FLOAT,
	PRIMARY KEY (token_hash),
	FOREIGN KEY(account_id) REFERENCES accounts (account_id)
)

;


CREATE TABLE favorite_movies (
	movie_id INTEGER NOT NULL,
	liked BOOLEAN NOT NULL,
	updated_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (movie_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;

CREATE INDEX idx_favorite_recent ON favorite_movies (liked, updated_at DESC);


CREATE TABLE model_runs (
	run_id VARCHAR(100) NOT NULL,
	split_id VARCHAR(100) NOT NULL,
	algorithm VARCHAR(80) NOT NULL,
	scope VARCHAR(30) NOT NULL,
	config JSON,
	metrics JSON,
	artifact_path VARCHAR(600),
	fit_seconds FLOAT,
	created_at VARCHAR(40),
	stale BOOLEAN NOT NULL,
	PRIMARY KEY (run_id),
	FOREIGN KEY(split_id) REFERENCES data_splits (split_id)
)

;


CREATE TABLE movie_genres (
	movie_id INTEGER NOT NULL,
	genre_id INTEGER NOT NULL,
	PRIMARY KEY (movie_id, genre_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id),
	FOREIGN KEY(genre_id) REFERENCES genres (genre_id)
)

;


CREATE TABLE personal_records (
	record_id VARCHAR(40) NOT NULL,
	douban_id VARCHAR(20),
	movie_id INTEGER,
	title VARCHAR(300) NOT NULL,
	original_title VARCHAR(300) NOT NULL,
	year INTEGER,
	genres JSON NOT NULL,
	status VARCHAR(12) NOT NULL,
	rating FLOAT,
	marked_at VARCHAR(10) NOT NULL,
	source VARCHAR(20) NOT NULL,
	updated_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (record_id),
	CHECK (rating IS NULL OR (rating >= 0.5 AND rating <= 5)),
	CHECK (status IN ('watched', 'wish', 'watching')),
	UNIQUE (douban_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;

CREATE INDEX idx_personal_movie ON personal_records (movie_id);


CREATE TABLE ratings (
	user_id INTEGER NOT NULL,
	movie_id INTEGER NOT NULL,
	rating INTEGER NOT NULL,
	timestamp INTEGER NOT NULL,
	PRIMARY KEY (user_id, movie_id),
	CONSTRAINT rating_range CHECK (rating BETWEEN 1 AND 5),
	FOREIGN KEY(user_id) REFERENCES users (user_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;

CREATE INDEX idx_ratings_movie ON ratings (movie_id, user_id);

CREATE INDEX idx_ratings_user_time ON ratings (user_id, timestamp DESC);


CREATE TABLE recovery_codes (
	code_id SERIAL NOT NULL,
	account_id VARCHAR(32) NOT NULL,
	code_hash VARCHAR(64) NOT NULL,
	created_at FLOAT NOT NULL,
	used_at FLOAT,
	PRIMARY KEY (code_id),
	FOREIGN KEY(account_id) REFERENCES accounts (account_id),
	UNIQUE (code_hash)
)

;

CREATE INDEX idx_recovery_owner ON recovery_codes (account_id);


CREATE TABLE split_ratings (
	split_id VARCHAR(100) NOT NULL,
	user_id INTEGER NOT NULL,
	movie_id INTEGER NOT NULL,
	rating INTEGER NOT NULL,
	timestamp INTEGER NOT NULL,
	subset VARCHAR(8) NOT NULL,
	PRIMARY KEY (split_id, user_id, movie_id),
	CHECK (rating BETWEEN 1 AND 5),
	CHECK (subset IN ('train','valid','test')),
	FOREIGN KEY(split_id) REFERENCES data_splits (split_id),
	FOREIGN KEY(user_id) REFERENCES users (user_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;

CREATE INDEX idx_split_subset ON split_ratings (split_id, subset);


CREATE TABLE tag_items (
	source VARCHAR(100) NOT NULL,
	external_id VARCHAR(200) NOT NULL,
	movie_id INTEGER,
	PRIMARY KEY (source, external_id),
	FOREIGN KEY(source) REFERENCES tag_sources (source),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;

CREATE INDEX idx_tag_items_movie ON tag_items (movie_id);


CREATE TABLE ease_relations (
	run_id VARCHAR(100) NOT NULL,
	source_movie_id INTEGER NOT NULL,
	target_movie_id INTEGER NOT NULL,
	rank INTEGER NOT NULL,
	weight FLOAT NOT NULL,
	PRIMARY KEY (run_id, source_movie_id, target_movie_id),
	UNIQUE (run_id, source_movie_id, rank),
	CHECK (source_movie_id <> target_movie_id AND weight > 0 AND rank BETWEEN 1 AND 50),
	FOREIGN KEY(run_id) REFERENCES model_runs (run_id),
	FOREIGN KEY(source_movie_id) REFERENCES movies (movie_id),
	FOREIGN KEY(target_movie_id) REFERENCES movies (movie_id)
)

;


CREATE TABLE movie_similarities (
	run_id VARCHAR(100) NOT NULL,
	movie_id INTEGER NOT NULL,
	neighbor_id INTEGER NOT NULL,
	similarity FLOAT NOT NULL,
	common_users INTEGER NOT NULL,
	neighbor_rank INTEGER NOT NULL,
	PRIMARY KEY (run_id, movie_id, neighbor_id),
	CHECK (movie_id <> neighbor_id),
	CHECK (similarity > 0 AND similarity <= 1),
	UNIQUE (run_id, movie_id, neighbor_rank),
	FOREIGN KEY(run_id) REFERENCES model_runs (run_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id),
	FOREIGN KEY(neighbor_id) REFERENCES movies (movie_id)
)

;

CREATE INDEX idx_similarity_lookup ON movie_similarities (run_id, movie_id, similarity DESC, neighbor_id);


CREATE TABLE movie_stats (
	run_id VARCHAR(100) NOT NULL,
	movie_id INTEGER NOT NULL,
	bias FLOAT,
	rating_count INTEGER,
	average_rating FLOAT,
	popularity_bin INTEGER,
	PRIMARY KEY (run_id, movie_id),
	CHECK (popularity_bin BETWEEN 0 AND 2),
	FOREIGN KEY(run_id) REFERENCES model_runs (run_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;


CREATE TABLE recommendation_results (
	run_id VARCHAR(100) NOT NULL,
	user_id INTEGER NOT NULL,
	rank INTEGER NOT NULL,
	movie_id INTEGER NOT NULL,
	raw_prediction FLOAT,
	selection_objective FLOAT,
	explanation JSON,
	PRIMARY KEY (run_id, user_id, rank),
	UNIQUE (run_id, user_id, movie_id),
	FOREIGN KEY(run_id) REFERENCES model_runs (run_id),
	FOREIGN KEY(user_id) REFERENCES users (user_id),
	FOREIGN KEY(movie_id) REFERENCES movies (movie_id)
)

;


CREATE TABLE tag_assignments (
	source VARCHAR(100) NOT NULL,
	external_id VARCHAR(200) NOT NULL,
	category VARCHAR(64) NOT NULL,
	label VARCHAR(160) NOT NULL,
	PRIMARY KEY (source, external_id, category, label),
	FOREIGN KEY(source, external_id) REFERENCES tag_items (source, external_id) ON DELETE CASCADE
)

;

CREATE INDEX idx_tag_reverse_lookup ON tag_assignments (source, category, label);


CREATE TABLE user_profiles (
	run_id VARCHAR(100) NOT NULL,
	user_id INTEGER NOT NULL,
	bias FLOAT,
	rating_count INTEGER,
	like_count INTEGER,
	popularity_profile JSON,
	PRIMARY KEY (run_id, user_id),
	FOREIGN KEY(run_id) REFERENCES model_runs (run_id),
	FOREIGN KEY(user_id) REFERENCES users (user_id)
)

;


CREATE TABLE user_similarities (
	run_id VARCHAR(100) NOT NULL,
	user_id INTEGER NOT NULL,
	neighbor_id INTEGER NOT NULL,
	similarity FLOAT NOT NULL,
	common_movies INTEGER NOT NULL,
	rank INTEGER NOT NULL,
	PRIMARY KEY (run_id, user_id, neighbor_id),
	UNIQUE (run_id, user_id, rank),
	CHECK (user_id <> neighbor_id AND similarity > 0 AND similarity <= 1 AND common_movies >= 10 AND rank BETWEEN 1 AND 80),
	FOREIGN KEY(run_id) REFERENCES model_runs (run_id),
	FOREIGN KEY(user_id) REFERENCES users (user_id),
	FOREIGN KEY(neighbor_id) REFERENCES users (user_id)
)

;
