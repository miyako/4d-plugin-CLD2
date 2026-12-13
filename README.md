# CLD2

Language detection for 4D. Give it any text, get the language back as an object.

CLD2 is a native wrapper around Google's [Compact Language Detector 2](https://github.com/CLD2Owners/cld2). Detection runs entirely offline, in-process, with no external data files or network calls.

```4d
$result:=CLD2("Bonjour tout le monde")
// $result.language     = "fr"
// $result.languageName = "FRENCH"
// $result.reliable     = True
```

## Features

- Detects **83 languages** out of the box
- Tells you whether the result is **reliable**, and returns the **top 3 candidates** with percentage shares for mixed-language text
- Native performance, no network access
- Universal macOS bundle (arm64 + x86_64) and Windows x64 in a single download

## Requirements

- 4D v21.1 or later
- macOS 10.13 or later, or Windows (x64)

## Installation

Download the latest release from the [Releases](../../releases) page.

### macOS & Windows (single download)

The release ZIP contains a universal `CLD2.bundle` that includes the Windows `.4DX` plugin.

1. Download `CLD2-X.Y.Z.zip` from the release
2. Extract it to get the `CLD2.bundle` folder
3. Copy `CLD2.bundle` into your database's **Plugins** folder (or your 4D application's **Plugins** folder)
4. Restart 4D

### macOS only (notarized DMG)

1. Download the `.dmg` from the release
2. Mount it and copy the `CLD2.bundle` into your **Plugins** folder
3. Restart 4D

## Command reference

### `CLD2`

```4d
$result:=CLD2($text)
```

| Parameter | Type | Direction | Description |
|---|---|---|---|
| `$text` | Text | in | The text to analyze |
| `$result` | Object | return | Detection results |

If `$text` is empty, an empty object is returned.

**Return object properties:**

| Property | Type | Description |
|---|---|---|
| `language` | Text | Most probable language code, lowercase (e.g. `"en"`, `"fr"`, `"ja"`; `"zh"` / `"zh-Hant"` for Chinese; `"un"` if undetermined) |
| `languageName` | Text | Upper-case English name (e.g. `"ENGLISH"`, `"CHINESE_T"`, `"Unknown"`) |
| `reliable` | Boolean | `True` if CLD2 is confident the top language is correct |
| `textBytes` | Integer | Bytes of letter text used for scoring (punctuation, digits and markup are excluded) |
| `languages` | Collection | Top 3 candidates, most probable first; each has `code` (Text), `name` (Text) and `percent` (Integer, approximate share of the text from 0 to 100) |

**Notes:**

- Detection works best on at least ~200 characters (about two sentences). Very short strings, lists of proper names or part numbers can be misdetected — check `reliable` before acting on the result.
- For mixed-language text, `languages` shows the split, e.g. 80% English and 20% French.
- Unused candidate slots are filled with `"un"` (`Unknown`) at 0%.

## Examples

Basic detection:

```4d
$result:=CLD2("This is a test in English")

If ($result.reliable)
	ALERT("Language: "+$result.languageName)
End if
```

Mixed-language text, showing every candidate:

```4d
$result:=CLD2("Le chat est sur la table. The cat is on the table.")

For each ($lang; $result.languages)
	// $lang.code, $lang.name, $lang.percent
End for each
```

Empty input:

```4d
$result:=CLD2("")
// $result = {} (empty object)
```

## Supported languages

CLD2 detects these 83 languages:

Afrikaans, Albanian, Arabic, Armenian, Azerbaijani, Basque, Belarusian, Bengali, Bihari, Bulgarian, Catalan, Cebuano, Cherokee, Croatian, Czech, Chinese (simplified), Chinese (traditional), Danish, Dhivehi, Dutch, English, Estonian, Finnish, French, Galician, Ganda, Georgian, German, Greek, Gujarati, Haitian Creole, Hebrew, Hindi, Hmong, Hungarian, Icelandic, Indonesian, Inuktitut, Irish, Italian, Javanese, Japanese, Kannada, Khmer, Kinyarwanda, Korean, Lao, Latvian, Limbu, Lithuanian, Macedonian, Malay, Malayalam, Maltese, Marathi, Nepali, Norwegian, Oriya, Persian, Polish, Portuguese, Punjabi, Romanian, Russian, Scots Gaelic, Serbian, Sinhalese, Slovak, Slovenian, Spanish, Swahili, Swedish, Syriac, Tagalog, Tamil, Telugu, Thai, Turkish, Ukrainian, Urdu, Vietnamese, Welsh, Yiddish.

## Development

Building from source and the release process are documented in [DEVELOPMENT.md](DEVELOPMENT.md). CI and release guards are documented in [.github/README.md](.github/README.md).

## License

The plugin wrapper is [MIT licensed](LICENSE). The bundled CLD2 library is licensed under the [Apache License 2.0](https://github.com/CLD2Owners/cld2/blob/master/LICENSE).
