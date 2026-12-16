import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import library

GB = 1024**3


def targets(name, files, kind="auto"):
    found, result = library.plan(name, files, kind)
    return found, sorted(t for _, t in result)


class Titles(unittest.TestCase):
    def test_titles(self):
        for raw, expected in {
            "Some.Movie.2010.1080p.BluRay.x264-GRP": ("Some Movie", "2010"),
            "Blade.Runner.2049.2017.2160p": ("Blade Runner 2049", "2017"),
            "1917.2019.1080p": ("1917", "2019"),
            "2012 (2009) [1080p]": ("2012", "2009"),
            "2001 A Space Odyssey (1968)": ("2001 A Space Odyssey", "1968"),
            "Big Buck Bunny": ("Big Buck Bunny", None),
            "Sintel.German.DL.720p.WEB-DL": ("Sintel", None),
            "[Group] Cool Show": ("Cool Show", None),
            "Der.Weisse.Hai.S01": ("Der Weisse Hai S01", None),
        }.items():
            with self.subTest(raw):
                self.assertEqual(library.clean_title(raw), expected)


class Plans(unittest.TestCase):
    def test_single_file_movie(self):
        self.assertEqual(targets("Film.2010.1080p.mkv", [("Film.2010.1080p.mkv", GB)]),
                         ("movie", ["movies/Film (2010)/Film (2010).mkv"]))

    def test_movie_with_sample_and_subtitles(self):
        files = [("Film.2010/film.mkv", GB), ("Film.2010/Sample/film-sample.mkv", 1000), ("Film.2010/Subs/2_English.srt", 5),
                 ("Film.2010/info.nfo", 1)]
        self.assertEqual(targets("Film.2010", files), ("movie", [
            "movies/Film (2010)/Film (2010).2.English.srt", "movies/Film (2010)/Film (2010).mkv"]))

    def test_series(self):
        files = [(f"Show.S02.1080p/Show.Name.2019.S02E0{n}.1080p.mkv", GB) for n in (1, 2)]
        files.append(("Show.S02.1080p/Show.Name.2019.S02E01.1080p.en.srt", 9))
        self.assertEqual(targets("Show.S02.1080p", files), ("show", [
            "shows/Show Name (2019)/Season 02/Show Name S02E01.en.srt",
            "shows/Show Name (2019)/Season 02/Show Name S02E01.mkv",
            "shows/Show Name (2019)/Season 02/Show Name S02E02.mkv"]))

    def test_series_name_from_torrent(self):
        self.assertEqual(targets("My Show Season 1", [("My Show Season 1/S01E03.mkv", GB)])[1],
                         ["shows/My Show/Season 01/My Show S01E03.mkv"])

    def test_episode_formats(self):
        for stem, expected in {"Show 1x02": "S01E02", "Show Staffel 1 Folge 12": "S01E12", "Show.S01E01E02": "S01E01-E02",
                               "Show.s1.e4": "S01E04"}.items():
            with self.subTest(stem):
                self.assertIn(f"Show {expected}.mkv", targets("x", [(stem + ".mkv", GB)])[1][0])

    def test_forced_show(self):
        self.assertEqual(targets("a", [("[Grp] Title - 05 [1080p].mkv", GB)], "show")[1],
                         ["shows/Title/Season 01/Title S01E05.mkv"])

    def test_collection_and_extras(self):
        files = [("C/A.2001.mkv", GB), ("C/B.2002.mkv", GB), ("C/Making Of.mkv", 1000)]
        self.assertEqual(targets("C", files), ("movie", [
            "movies/A (2001)/A (2001).mkv", "movies/A (2001)/extras/Making Of.mkv", "movies/B (2002)/B (2002).mkv"]))

    def test_resolution_is_not_an_episode(self):
        self.assertEqual(targets("Film", [("Film 1920x1080.mkv", GB)])[0], "movie")

    def test_other(self):
        self.assertEqual(targets("debian.iso", [("debian.iso", GB)]), ("other", []))
        self.assertEqual(targets("a", [("a.mkv", GB)], "other"), ("other", []))

    def test_hostile_names_stay_inside(self):
        for name in ("..", "../../etc", "/etc/passwd", "a\x00b", "...", "\n"):
            for kind in ("movie", "show"):
                for target in targets(name, [(name + ".mkv", GB)], kind)[1]:
                    self.assertNotIn("..", target.split("/"))
                    self.assertTrue(target.startswith(("movies/", "shows/")))
                    self.assertNotIn("\x00", target)


class Files(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.media = os.path.realpath(self.temp.name)
        self.downloads = os.path.join(self.media, "downloads")
        os.makedirs(self.downloads)

    def write(self, name, text):
        with open(os.path.join(self.downloads, name), "w") as handle:
            handle.write(text)

    def test_place_and_remove(self):
        self.write("a.mkv", "a")
        self.write("b.mkv", "b")
        target = "movies/A/A.mkv"
        first = library.place(self.downloads, self.media, [("a.mkv", target)])
        self.assertTrue(os.path.samefile(os.path.join(self.downloads, "a.mkv"), os.path.join(self.media, first[0])))
        self.assertEqual(library.place(self.downloads, self.media, [("a.mkv", target)]), first)
        second = library.place(self.downloads, self.media, [("b.mkv", target)])
        self.assertEqual(os.path.basename(second[0]), "A - 2.mkv")
        library.remove(self.media, first)
        self.assertTrue(os.path.isdir(os.path.join(self.media, "movies", "A")))
        library.remove(self.media, second)
        self.assertEqual(os.listdir(os.path.join(self.media, "movies")), [])
        self.assertTrue(os.path.exists(os.path.join(self.downloads, "a.mkv")))

    def test_refuses_to_leave_download_dir(self):
        with self.assertRaises(ValueError):
            library.place(self.downloads, self.media, [("../secret.mkv", "movies/A/A.mkv")])


if __name__ == "__main__":
    unittest.main()
