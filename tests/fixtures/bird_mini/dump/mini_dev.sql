--
-- Synthetic fixture in pg_dump plain format (scripts/make_bird_mini.py); not BIRD data
--

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

CREATE TABLE public.patron (
    patron_id integer NOT NULL,
    name text,
    city text,
    vip boolean
);


ALTER TABLE public.patron OWNER TO fixture_author;

CREATE TABLE public.sale (
    sale_id integer NOT NULL,
    patron_id integer,
    amount numeric(8,2),
    weight double precision,
    sold_on date
);


ALTER TABLE public.sale OWNER TO fixture_author;

CREATE TABLE public.item_code (
    code text NOT NULL,
    label text
);


ALTER TABLE public.item_code OWNER TO fixture_author;

CREATE TABLE public.club (
    club_id integer NOT NULL,
    club_name text,
    founded integer
);


ALTER TABLE public.club OWNER TO fixture_author;

CREATE TABLE public.game (
    game_id integer NOT NULL,
    home_id integer,
    away_id integer,
    home_goals integer,
    away_goals integer,
    played_on date
);


ALTER TABLE public.game OWNER TO fixture_author;

CREATE TABLE public.scorer (
    scorer_id integer NOT NULL,
    club_id integer,
    scorer_name text,
    goals integer,
    nickname text
);


ALTER TABLE public.scorer OWNER TO fixture_author;

COPY public.patron (patron_id, name, city, vip) FROM stdin;
1	Ada	Lyon	t
2	Bram	Lyon	t
3	Cleo	Porto	f
4	Dirk	\N	f
5	Esme	Lyon, Rhone	f
6	Finn	Oslo	t
7	Gaia	\N	f
8	Hugo	Porto	f
\.


COPY public.sale (sale_id, patron_id, amount, weight, sold_on) FROM stdin;
1	1	120.50	1.1	2026-01-03
2	1	80.00	0.2	2026-01-09
3	2	15.25	2.7	2026-02-01
4	3	300.00	0.1	2026-02-14
5	3	42.10	3.3	2026-03-02
6	5	9.99	0.7	2026-03-15
7	6	250.00	1.9	2026-04-01
8	8	61.17	0.4	2026-04-20
\.


COPY public.item_code (code, label) FROM stdin;
0042	bolt
0107	nut
1200	washer
0009	pin
\.


COPY public.club (club_id, club_name, founded) FROM stdin;
1	North Owls	1901
2	River Foxes	1923
3	Hill Bears	1950
4	Lake Herons	1988
\.


COPY public.game (game_id, home_id, away_id, home_goals, away_goals, played_on) FROM stdin;
1	1	2	2	1	2026-05-02
2	3	4	0	0	2026-05-02
3	2	3	1	3	2026-05-09
4	4	1	2	2	2026-05-09
5	1	3	4	0	2026-05-16
6	2	4	1	1	2026-05-16
\.


COPY public.scorer (scorer_id, club_id, scorer_name, goals, nickname) FROM stdin;
1	1	Ivo	4	Ice
2	1	Jana	2	\N
3	2	Kai	3	\N
4	3	Lena	3	Lynx
5	3	Milo	0	\N
6	4	Nora	3	\N
7	4	Otto	1	Ox
8	2	Pia	0	\N
\.


ALTER TABLE ONLY public.patron
    ADD CONSTRAINT patron_pkey PRIMARY KEY (patron_id);

ALTER TABLE ONLY public.sale
    ADD CONSTRAINT sale_pkey PRIMARY KEY (sale_id);

ALTER TABLE ONLY public.item_code
    ADD CONSTRAINT item_code_pkey PRIMARY KEY (code);

ALTER TABLE ONLY public.club
    ADD CONSTRAINT club_pkey PRIMARY KEY (club_id);

ALTER TABLE ONLY public.game
    ADD CONSTRAINT game_pkey PRIMARY KEY (game_id);

ALTER TABLE ONLY public.scorer
    ADD CONSTRAINT scorer_pkey PRIMARY KEY (scorer_id);

