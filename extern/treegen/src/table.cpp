#include "table.hpp"

#include <charconv>

namespace treegen {

const Row::Cell* Row::find(std::string_view name) const {
  for (const Cell& cell : cells_)
    if (cell.name == name) return &cell;
  return nullptr;
}

double Row::number(std::string_view name, double otherwise) const {
  const Cell* cell = find(name);
  return cell && !cell->is_text ? cell->number : otherwise;
}

std::optional<double> Row::maybe(std::string_view name) const {
  const Cell* cell = find(name);
  return cell && !cell->is_text ? std::optional(cell->number) : std::nullopt;
}

std::string_view Row::text(std::string_view name) const {
  const Cell* cell = find(name);
  return cell ? cell->word : std::string_view();
}

std::vector<double> Row::numbers(std::string_view name) const {
  std::vector<double> list;
  const std::string start = std::string(name) + ".";
  for (const Cell& cell : cells_)
    if (cell.name.starts_with(start) && !cell.name.ends_with(".length")) list.push_back(cell.number);
  return list;
}

Row Row::part(std::string_view name) const {
  Row inner;
  for (const Cell& cell : cells_)
    if (cell.name.size() > name.size() && cell.name.starts_with(name) && cell.name[name.size()] == '.')
      inner.cells_.push_back({cell.name.substr(name.size() + 1), cell.word, cell.number, cell.is_text});
  return inner;
}

Table::Table(std::span<const char* const> lines) {
  for (const std::string_view line : lines) {
    size_t at = line.find('\t');
    const std::string_view name = line.substr(0, at);
    Row row;
    while (at != std::string_view::npos) {
      const size_t end = line.find('\t', at + 1);
      const std::string_view cell = line.substr(at + 1, end == std::string_view::npos ? end : end - at - 1);
      const size_t split = cell.find('=');
      const std::string_view value = cell.substr(split + 1);
      if (value.starts_with('\'')) row.cells_.push_back({cell.substr(0, split), value.substr(1), 0, true});
      else {
        double number = 0;
        std::from_chars(value.data(), value.data() + value.size(), number);
        row.cells_.push_back({cell.substr(0, split), value, number, false});
      }
      at = end;
    }
    rows_.emplace(name, std::move(row));
    names_.push_back(name);
  }
}

const Row& Table::operator[](std::string_view name) const {
  static const Row nothing;
  const auto found = rows_.find(name);
  return found == rows_.end() ? nothing : found->second;
}

}  // namespace treegen
